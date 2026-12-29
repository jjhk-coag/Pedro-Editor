"""Pure-Python PDF scale calibration, geometry measurement, and annotation engine."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

import pymupdf

from pedro_editor.core.exceptions import InvalidInputError, InvalidPageRangeError
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus

PDF_POINTS_PER_INCH = 72.0
MM_PER_INCH = 25.4
MM_PER_PDF_POINT = 25.4 / 72.0

_LENGTH_MM_PER_UNIT: dict[MeasureUnit, float] = {}
_AREA_MM2_PER_UNIT: dict[MeasureUnit, float] = {}


class MeasureUnit(StrEnum):
    """Display unit for architectural and engineering measurements."""

    MM = "mm"
    CM = "cm"
    M = "m"


class MeasurementKind(StrEnum):
    """Supported geometric measurement types."""

    DISTANCE = "distance"
    POLYLINE = "polyline"
    AREA = "area"
    ANGLE = "angle"


class LineStyle(StrEnum):
    """Visual stroke style for measurement lines."""

    SOLID = "solid"
    DASHED = "dashed"
    DOTTED = "dotted"
    WAVY = "wavy"
    DOUBLE = "double"


_LENGTH_MM_PER_UNIT.update(
    {
        MeasureUnit.MM: 1.0,
        MeasureUnit.CM: 10.0,
        MeasureUnit.M: 1000.0,
    }
)
_AREA_MM2_PER_UNIT.update(
    {
        MeasureUnit.MM: 1.0,
        MeasureUnit.CM: 100.0,
        MeasureUnit.M: 1_000_000.0,
    }
)


def _validate_finite_number(value: object, name: str) -> float:
    """Validate that ``value`` is a finite, non-boolean real number and return it as float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidInputError(f"{name} must be a finite number, got {value!r}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise InvalidInputError(f"{name} must be finite, got {value!r}")
    return numeric


def _validate_positive_number(value: object, name: str) -> float:
    """Validate that ``value`` is a strictly positive, finite, non-boolean real number."""
    numeric = _validate_finite_number(value, name)
    if numeric <= 0.0:
        raise InvalidInputError(f"{name} must be > 0, got {value!r}")
    return numeric


def _format_ratio_denominator(denominator: float) -> str:
    """Format ratio denominators cleanly (e.g. ``50.0`` -> ``"1:50"``, ``12.5`` -> ``"1:12.5"``)."""
    if denominator.is_integer():
        return f"1:{int(denominator)}"
    return f"1:{denominator:g}"


@dataclass(frozen=True)
class Point2D:
    """Immutable 2D point in PDF point coordinates."""

    x: float
    y: float

    def __post_init__(self) -> None:
        x = _validate_finite_number(self.x, "Point2D.x")
        y = _validate_finite_number(self.y, "Point2D.y")
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)


@dataclass(frozen=True)
class ScaleCalibration:
    """Mapping from PDF point units to real-world millimetres."""

    mm_per_point: float
    label: str
    scale_ratio: float | None = None

    def __post_init__(self) -> None:
        mm_per_pt = _validate_positive_number(self.mm_per_point, "mm_per_point")
        object.__setattr__(self, "mm_per_point", mm_per_pt)
        if self.scale_ratio is not None:
            ratio = _validate_positive_number(self.scale_ratio, "scale_ratio")
            object.__setattr__(self, "scale_ratio", ratio)

    @classmethod
    def from_ratio(cls, denominator: float) -> ScaleCalibration:
        """Create a calibration from a drawing scale ratio ``1:denominator``."""
        denom = _validate_positive_number(denominator, "denominator")
        return cls(
            mm_per_point=MM_PER_PDF_POINT * denom,
            label=_format_ratio_denominator(denom),
            scale_ratio=denom,
        )

    @classmethod
    def from_reference_segment(
        cls,
        p1: Point2D,
        p2: Point2D,
        real_length: float,
        unit: MeasureUnit = MeasureUnit.M,
    ) -> ScaleCalibration:
        """Calibrate scale from a known segment between ``p1`` and ``p2``."""
        length = _validate_positive_number(real_length, "real_length")
        dist_pt = math.hypot(p2.x - p1.x, p2.y - p1.y)
        if dist_pt <= 1e-9:
            raise InvalidInputError(
                "Reference segment length in PDF points must be > 1e-9."
            )
        real_length_mm = length * _LENGTH_MM_PER_UNIT[unit]
        mm_per_pt = real_length_mm / dist_pt
        scale_ratio = mm_per_pt / MM_PER_PDF_POINT
        return cls(
            mm_per_point=mm_per_pt,
            label=f"Ref {length:g} {unit.value}",
            scale_ratio=scale_ratio,
        )


@dataclass(frozen=True)
class MeasurementSpec:
    """Declarative specification for a measurement annotation on a PDF page."""

    page_number: int
    kind: MeasurementKind
    points: tuple[Point2D, ...]
    unit: MeasureUnit = MeasureUnit.M
    calibration: ScaleCalibration = field(default_factory=lambda: ScaleCalibration.from_ratio(1.0))
    color: tuple[float, float, float] = (0.85, 0.12, 0.12)
    line_width: float = 1.5
    line_style: LineStyle = LineStyle.SOLID
    opacity: float = 1.0
    comment: str | None = None
    label_override: str | None = None
    author: str = "Pedro-Editor"

    def __post_init__(self) -> None:
        if isinstance(self.page_number, bool) or not isinstance(self.page_number, int):
            raise InvalidInputError(
                f"page_number must be an integer >= 1, got {self.page_number!r}"
            )
        if self.page_number < 1:
            raise InvalidInputError(f"page_number must be >= 1, got {self.page_number}")

        pts = tuple(self.points)
        object.__setattr__(self, "points", pts)

        if self.kind is MeasurementKind.DISTANCE and len(pts) != 2:
            raise InvalidInputError(
                f"DISTANCE measurement requires exactly 2 points, got {len(pts)}"
            )
        if self.kind is MeasurementKind.POLYLINE and len(pts) < 2:
            raise InvalidInputError(
                f"POLYLINE measurement requires at least 2 points, got {len(pts)}"
            )
        if self.kind is MeasurementKind.AREA and len(pts) < 3:
            raise InvalidInputError(
                f"AREA measurement requires at least 3 points, got {len(pts)}"
            )
        if self.kind is MeasurementKind.ANGLE and len(pts) != 3:
            raise InvalidInputError(
                f"ANGLE measurement requires exactly 3 points (A, vertex, B), got {len(pts)}"
            )

        lw = _validate_positive_number(self.line_width, "line_width")
        object.__setattr__(self, "line_width", lw)

        op = _validate_finite_number(self.opacity, "opacity")
        if not (0.05 <= op <= 1.0):
            raise InvalidInputError(f"opacity must be in [0.05, 1.0], got {self.opacity!r}")
        object.__setattr__(self, "opacity", op)

        if isinstance(self.line_style, str) and not isinstance(self.line_style, LineStyle):
            object.__setattr__(self, "line_style", LineStyle(self.line_style))

        if len(self.color) != 3:
            raise InvalidInputError(
                f"color must be an RGB 3-tuple in [0.0, 1.0], got {self.color!r}"
            )
        rgb: list[float] = []
        for idx, component in enumerate(self.color):
            val = _validate_finite_number(component, f"color[{idx}]")
            if not (0.0 <= val <= 1.0):
                raise InvalidInputError(
                    f"color[{idx}] must be in [0.0, 1.0], got {component!r}"
                )
            rgb.append(val)
        object.__setattr__(self, "color", (rgb[0], rgb[1], rgb[2]))


@dataclass(frozen=True)
class MeasurementValue:
    """Computed numeric and formatted result for a geometric measurement."""

    kind: MeasurementKind
    value_mm: float
    value_in_unit: float
    unit: MeasureUnit
    unit_suffix: str
    formatted: str
    perimeter_in_unit: float | None = None


def compute_distance(
    p1: Point2D,
    p2: Point2D,
    calibration: ScaleCalibration,
    unit: MeasureUnit = MeasureUnit.M,
) -> MeasurementValue:
    """Compute the calibrated straight-line distance between two points."""
    dist_pt = math.hypot(p2.x - p1.x, p2.y - p1.y)
    value_mm = dist_pt * calibration.mm_per_point
    value_in_unit = value_mm / _LENGTH_MM_PER_UNIT[unit]
    unit_suffix = unit.value
    return MeasurementValue(
        kind=MeasurementKind.DISTANCE,
        value_mm=value_mm,
        value_in_unit=value_in_unit,
        unit=unit,
        unit_suffix=unit_suffix,
        formatted=f"{value_in_unit:.2f} {unit_suffix}",
    )


def compute_polyline_length(
    points: Sequence[Point2D],
    calibration: ScaleCalibration,
    unit: MeasureUnit = MeasureUnit.M,
) -> MeasurementValue:
    """Compute the calibrated cumulative length of an open polyline."""
    if len(points) < 2:
        raise InvalidInputError(
            f"compute_polyline_length requires at least 2 points, got {len(points)}"
        )
    total_pt = sum(
        math.hypot(points[i + 1].x - points[i].x, points[i + 1].y - points[i].y)
        for i in range(len(points) - 1)
    )
    value_mm = total_pt * calibration.mm_per_point
    value_in_unit = value_mm / _LENGTH_MM_PER_UNIT[unit]
    unit_suffix = unit.value
    return MeasurementValue(
        kind=MeasurementKind.POLYLINE,
        value_mm=value_mm,
        value_in_unit=value_in_unit,
        unit=unit,
        unit_suffix=unit_suffix,
        formatted=f"{value_in_unit:.2f} {unit_suffix}",
    )


def compute_polygon_area(
    points: Sequence[Point2D],
    calibration: ScaleCalibration,
    unit: MeasureUnit = MeasureUnit.M,
) -> MeasurementValue:
    """Compute calibrated polygon area (Shoelace formula) and closed perimeter."""
    if len(points) < 3:
        raise InvalidInputError(
            f"compute_polygon_area requires at least 3 points, got {len(points)}"
        )
    n = len(points)
    shoelace = 0.0
    perimeter_pt = 0.0
    for i in range(n):
        p_curr = points[i]
        p_next = points[(i + 1) % n]
        shoelace += p_curr.x * p_next.y - p_next.x * p_curr.y
        perimeter_pt += math.hypot(p_next.x - p_curr.x, p_next.y - p_curr.y)

    area_pt2 = 0.5 * abs(shoelace)
    value_mm2 = area_pt2 * (calibration.mm_per_point**2)
    value_in_unit = value_mm2 / _AREA_MM2_PER_UNIT[unit]
    perimeter_in_unit = (perimeter_pt * calibration.mm_per_point) / _LENGTH_MM_PER_UNIT[unit]
    unit_suffix = f"{unit.value}²"
    return MeasurementValue(
        kind=MeasurementKind.AREA,
        value_mm=value_mm2,
        value_in_unit=value_in_unit,
        unit=unit,
        unit_suffix=unit_suffix,
        formatted=f"{value_in_unit:.2f} {unit_suffix}",
        perimeter_in_unit=perimeter_in_unit,
    )


def compute_angle(
    p_a: Point2D,
    p_vertex: Point2D,
    p_b: Point2D,
) -> MeasurementValue:
    """Compute the interior angle in degrees at ``p_vertex`` between rays to ``p_a`` and ``p_b``."""
    ux, uy = p_a.x - p_vertex.x, p_a.y - p_vertex.y
    vx, vy = p_b.x - p_vertex.x, p_b.y - p_vertex.y
    lu = math.hypot(ux, uy)
    lv = math.hypot(vx, vy)
    if lu <= 1e-9 or lv <= 1e-9:
        deg = 0.0
    else:
        cos_t = max(-1.0, min(1.0, (ux * vx + uy * vy) / (lu * lv)))
        deg = math.degrees(math.acos(cos_t))
    return MeasurementValue(
        kind=MeasurementKind.ANGLE,
        value_mm=deg,
        value_in_unit=deg,
        unit=MeasureUnit.M,
        unit_suffix="°",
        formatted=f"{deg:.1f}°",
    )


def evaluate_measurement(spec: MeasurementSpec) -> MeasurementValue:
    """Evaluate a :class:`MeasurementSpec` into a :class:`MeasurementValue`."""
    if spec.kind is MeasurementKind.DISTANCE:
        return compute_distance(spec.points[0], spec.points[1], spec.calibration, spec.unit)
    if spec.kind is MeasurementKind.POLYLINE:
        return compute_polyline_length(spec.points, spec.calibration, spec.unit)
    if spec.kind is MeasurementKind.ANGLE:
        return compute_angle(spec.points[0], spec.points[1], spec.points[2])
    return compute_polygon_area(spec.points, spec.calibration, spec.unit)


def _compute_anchor(spec: MeasurementSpec) -> tuple[float, float]:
    """Compute a representative anchor point for placing a measurement label callout."""
    if spec.kind is MeasurementKind.DISTANCE:
        p1, p2 = spec.points
        return (0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y))
    if spec.kind is MeasurementKind.ANGLE:
        p_v = spec.points[1]
        return (p_v.x, p_v.y)
    if spec.kind is MeasurementKind.POLYLINE:
        mid_idx = len(spec.points) // 2
        p_mid = spec.points[mid_idx]
        return (p_mid.x, p_mid.y)
    cx = sum(p.x for p in spec.points) / len(spec.points)
    cy = sum(p.y for p in spec.points) / len(spec.points)
    return (cx, cy)


def _clamped_label_rect(
    anchor_x: float,
    anchor_y: float,
    text: str,
    page_rect: pymupdf.Rect,
    *,
    fontsize: float = 10.0,
) -> pymupdf.Rect:
    """Compute a callout rectangle near ``(anchor_x, anchor_y)`` clamped inside ``page_rect``."""
    lines = text.splitlines() or [text]
    max_chars = max(len(line) for line in lines)
    width = max(56.0, max_chars * (fontsize * 0.62) + 14.0)
    height = len(lines) * (fontsize + 3.0) + 8.0

    # Handle very small pages defensively.
    max_w = max(10.0, page_rect.width - 4.0)
    max_h = max(10.0, page_rect.height - 4.0)
    width = min(width, max_w)
    height = min(height, max_h)

    x0 = anchor_x - width * 0.5
    y0 = anchor_y - height - 4.0

    min_x = page_rect.x0 + 2.0
    max_x = page_rect.x1 - 2.0 - width
    min_y = page_rect.y0 + 2.0
    max_y = page_rect.y1 - 2.0 - height

    x0 = min(max(x0, min_x), max(min_x, max_x))
    y0 = min(max(y0, min_y), max(min_y, max_y))

    return pymupdf.Rect(x0, y0, x0 + width, y0 + height)


def resize_measurement_to_length(spec: MeasurementSpec, target_length: float) -> MeasurementSpec:
    """Return a copy of ``spec`` resized to match ``target_length`` in ``spec.unit``.

    For ``DISTANCE``, keeps ``points[0]`` anchored and moves ``points[1]`` along the
    current segment direction. For ``POLYLINE``, scales all vertices uniformly around
    ``points[0]`` to match the requested cumulative length.
    """
    length = _validate_positive_number(target_length, "target_length")
    if spec.kind not in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE):
        raise InvalidInputError(
            f"resize_measurement_to_length supports only DISTANCE/POLYLINE, got {spec.kind.value}"
        )
    target_pt = (length * _LENGTH_MM_PER_UNIT[spec.unit]) / spec.calibration.mm_per_point
    pts = spec.points
    anchor = pts[0]

    if spec.kind is MeasurementKind.DISTANCE:
        dx = pts[1].x - anchor.x
        dy = pts[1].y - anchor.y
        cur_pt = math.hypot(dx, dy)
        ux, uy = (dx / cur_pt, dy / cur_pt) if cur_pt > 1e-9 else (1.0, 0.0)
        new_end = Point2D(anchor.x + ux * target_pt, anchor.y + uy * target_pt)
        return replace(spec, points=(anchor, new_end))

    cur_pt = sum(
        math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y)
        for i in range(len(pts) - 1)
    )
    if cur_pt <= 1e-9:
        raise InvalidInputError("Cannot resize a zero-length polyline.")
    factor = target_pt / cur_pt
    scaled = tuple(
        Point2D(anchor.x + (p.x - anchor.x) * factor, anchor.y + (p.y - anchor.y) * factor)
        for p in pts
    )
    return replace(spec, points=scaled)


def _border_kwargs(spec: MeasurementSpec) -> dict[str, object]:
    if spec.line_style is LineStyle.DASHED:
        return {"width": spec.line_width, "dashes": [6, 4]}
    if spec.line_style is LineStyle.DOTTED:
        return {"width": spec.line_width, "dashes": [2, 3]}
    return {"width": spec.line_width}


def apply_measurements(
    input_path: Path,
    output_path: Path,
    measurements: Sequence[MeasurementSpec],
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Write measurement geometry and label annotations to a copy of ``input_path``.

    All annotations are standard PDF annotations (Line, PolyLine, Polygon + FreeText
    label callout), so they remain editable in PDF viewers and can be flattened into
    static content via :func:`pedro_editor.core.flatten.flatten_pdf`.
    """
    if len(measurements) < 1:
        raise InvalidInputError("measurements must contain at least one MeasurementSpec.")

    resolved_output = ensure_safe_output_path(
        output_path,
        [input_path],
        allow_overwrite=allow_overwrite,
    )

    annotations_added = 0
    modified_pages: set[int] = set()

    with open_pdf(input_path, password=password) as doc:
        page_count = doc.page_count
        for spec in measurements:
            if spec.page_number > page_count:
                raise InvalidPageRangeError(
                    f"Measurement page_number {spec.page_number} is out of bounds "
                    f"for {page_count}-page document."
                )

        for spec in measurements:
            page = doc[spec.page_number - 1]
            value = evaluate_measurement(spec)
            label_text = (
                spec.label_override if spec.label_override is not None else value.formatted
            )

            content_text = (
                f"{label_text}\n{spec.comment.strip()}"
                if spec.comment and spec.comment.strip()
                else label_text
            )

            if spec.kind is MeasurementKind.DISTANCE:
                p1, p2 = spec.points
                annot = page.add_line_annot((p1.x, p1.y), (p2.x, p2.y))
                annot.set_line_ends(pymupdf.PDF_ANNOT_LE_BUTT, pymupdf.PDF_ANNOT_LE_BUTT)
                annot.set_colors(stroke=spec.color)
                annot.set_border(**_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                annot.set_info(title=spec.author, content=content_text)
                annot.update()
                annotations_added += 1
            elif spec.kind in (MeasurementKind.POLYLINE, MeasurementKind.ANGLE):
                annot = page.add_polyline_annot([(p.x, p.y) for p in spec.points])
                annot.set_colors(stroke=spec.color)
                annot.set_border(**_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                annot.set_info(title=spec.author, content=content_text)
                annot.update()
                annotations_added += 1
            else:
                annot = page.add_polygon_annot([(p.x, p.y) for p in spec.points])
                annot.set_colors(stroke=spec.color, fill=spec.color)
                annot.set_opacity(min(0.22, spec.opacity))
                annot.set_border(**_border_kwargs(spec))
                annot.set_info(title=spec.author, content=content_text)
                annot.update()
                annotations_added += 1

            # Base14 Helvetica renders U+00B2 ('²') cleanly in PyMuPDF.
            # Note: border_color is omitted because PyMuPDF forbids it when richtext=False,
            # and richtext=True degrades font/color/alignment fidelity.
            display_label = (
                f"{label_text}\n{spec.comment.strip()}"
                if spec.comment and spec.comment.strip()
                else label_text
            )
            ax, ay = _compute_anchor(spec)
            label_rect = _clamped_label_rect(ax, ay, display_label, page.rect, fontsize=10.0)
            label_annot = page.add_freetext_annot(
                label_rect,
                display_label,
                fontsize=10,
                fontname="helv",
                text_color=spec.color,
                fill_color=(1.0, 1.0, 0.94),
                align=pymupdf.TEXT_ALIGN_CENTER,
            )
            label_annot.set_info(title=spec.author, content=display_label)
            label_annot.update()
            annotations_added += 1

            modified_pages.add(spec.page_number)

        with atomic_output_path(resolved_output) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "measurements_applied": len(measurements),
        "annotations_added": annotations_added,
        "pages_modified": len(modified_pages),
    }

    return OperationResult(
        operation="apply_measurements",
        input_paths=(input_path.resolve(),),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )
