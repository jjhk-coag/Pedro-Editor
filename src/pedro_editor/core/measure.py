"""Pure-Python PDF scale calibration, geometry measurement, and annotation engine."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import lru_cache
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


class LabelShape(StrEnum):
    """Container geometry for measurement and annotation labels."""

    RECT = "rect"
    ROUNDED = "rounded"
    PILL = "pill"
    HEXAGON = "hexagon"
    BUBBLE = "bubble"
    UNDERLINE_ONLY = "underline_only"
    NONE = "none"


class LabelBorderStyle(StrEnum):
    """Border stroke style for styled comment and measurement labels."""

    NONE = "none"
    SOLID = "solid"
    DASHED = "dashed"
    DOTTED = "dotted"
    DOUBLE = "double"


class LineEndStyle(StrEnum):
    """End-cap marker style for dimension lines, arrows, and polylines."""

    NONE = "none"
    BUTT = "butt"
    CLOSED_ARROW = "closed_arrow"
    OPEN_ARROW = "open_arrow"
    TICK = "tick"
    DOT = "dot"
    DIAMOND = "diamond"


_LINE_END_TO_PDF: dict[LineEndStyle, int] = {
    LineEndStyle.NONE: pymupdf.PDF_ANNOT_LE_NONE,
    LineEndStyle.BUTT: pymupdf.PDF_ANNOT_LE_BUTT,
    LineEndStyle.CLOSED_ARROW: pymupdf.PDF_ANNOT_LE_CLOSED_ARROW,
    LineEndStyle.OPEN_ARROW: pymupdf.PDF_ANNOT_LE_OPEN_ARROW,
    LineEndStyle.TICK: pymupdf.PDF_ANNOT_LE_SLASH,
    LineEndStyle.DOT: pymupdf.PDF_ANNOT_LE_CIRCLE,
    LineEndStyle.DIAMOND: pymupdf.PDF_ANNOT_LE_DIAMOND,
}

_FILLED_LINE_ENDS: frozenset[LineEndStyle] = frozenset(
    {LineEndStyle.CLOSED_ARROW, LineEndStyle.DOT, LineEndStyle.DIAMOND}
)

_STYLED_FONT_CANDIDATES: dict[tuple[bool, bool], tuple[str, ...]] = {
    (False, False): (
        "C:/Windows/Fonts/trebuc.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ),
    (True, False): (
        "C:/Windows/Fonts/trebucbd.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/calibrib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ),
    (False, True): (
        "C:/Windows/Fonts/trebucit.ttf",
        "C:/Windows/Fonts/ariali.ttf",
        "C:/Windows/Fonts/segoeuii.ttf",
        "C:/Windows/Fonts/calibrii.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
    ),
    (True, True): (
        "C:/Windows/Fonts/trebucbi.ttf",
        "C:/Windows/Fonts/arialbi.ttf",
        "C:/Windows/Fonts/segoeuiz.ttf",
        "C:/Windows/Fonts/calibriz.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf",
    ),
}

_BASE14_FONT_NAMES: dict[tuple[bool, bool], str] = {
    (False, False): "helv",
    (True, False): "hebo",
    (False, True): "heit",
    (True, True): "hebi",
}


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


def _validate_rgb_color(value: object, name: str) -> tuple[float, float, float]:
    """Validate an RGB 3-tuple with finite channel values in ``[0.0, 1.0]``."""
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise InvalidInputError(
            f"{name} must be an RGB 3-tuple in [0.0, 1.0], got {value!r}"
        )
    rgb: list[float] = []
    for idx, component in enumerate(value):
        val = _validate_finite_number(component, f"{name}[{idx}]")
        if not (0.0 <= val <= 1.0):
            raise InvalidInputError(
                f"{name}[{idx}] must be in [0.0, 1.0], got {component!r}"
            )
        rgb.append(val)
    return (rgb[0], rgb[1], rgb[2])


def _coerce_enum[E: StrEnum](value: object, enum_cls: type[E], name: str) -> E:
    """Coerce a ``StrEnum`` instance or matching string value, else raise ``InvalidInputError``."""
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError as exc:
            raise InvalidInputError(
                f"{name} must be a valid {enum_cls.__name__}, got {value!r}"
            ) from exc
    raise InvalidInputError(f"{name} must be a {enum_cls.__name__}, got {value!r}")


def _validate_bool(value: object, name: str) -> bool:
    """Validate that ``value`` is strictly a boolean."""
    if not isinstance(value, bool):
        raise InvalidInputError(f"{name} must be a bool, got {value!r}")
    return value


@dataclass(frozen=True)
class LabelStyle:
    """Visual styling specification for measurement labels and line/arrow captions."""

    shape: LabelShape = LabelShape.RECT
    opacity: float = 1.0
    bg_enabled: bool = True
    bg_color: tuple[float, float, float] = (1.0, 1.0, 0.94)
    bg_opacity: float = 0.93
    border_style: LabelBorderStyle = LabelBorderStyle.SOLID
    border_width: float = 1.0
    border_color: tuple[float, float, float] | None = None
    text_color: tuple[float, float, float] | None = None
    font_size: float = 9.5
    bold: bool = True
    italic: bool = False
    align_with_line: bool = False
    rotation: float = 0.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    show_leader: bool = True
    show_value: bool = True

    def __post_init__(self) -> None:
        shape = _coerce_enum(self.shape, LabelShape, "LabelStyle.shape")
        object.__setattr__(self, "shape", shape)

        op = _validate_finite_number(self.opacity, "LabelStyle.opacity")
        if not (0.05 <= op <= 1.0):
            raise InvalidInputError(
                f"LabelStyle.opacity must be in [0.05, 1.0], got {self.opacity!r}"
            )
        object.__setattr__(self, "opacity", op)

        object.__setattr__(self, "bg_enabled", _validate_bool(self.bg_enabled, "bg_enabled"))
        object.__setattr__(self, "bg_color", _validate_rgb_color(self.bg_color, "bg_color"))

        bg_op = _validate_finite_number(self.bg_opacity, "LabelStyle.bg_opacity")
        if not (0.0 <= bg_op <= 1.0):
            raise InvalidInputError(
                f"LabelStyle.bg_opacity must be in [0.0, 1.0], got {self.bg_opacity!r}"
            )
        object.__setattr__(self, "bg_opacity", bg_op)

        b_style = _coerce_enum(
            self.border_style, LabelBorderStyle, "LabelStyle.border_style"
        )
        object.__setattr__(self, "border_style", b_style)

        bw = _validate_positive_number(self.border_width, "LabelStyle.border_width")
        object.__setattr__(self, "border_width", bw)

        if self.border_color is not None:
            object.__setattr__(
                self,
                "border_color",
                _validate_rgb_color(self.border_color, "border_color"),
            )
        if self.text_color is not None:
            object.__setattr__(
                self,
                "text_color",
                _validate_rgb_color(self.text_color, "text_color"),
            )

        fs = _validate_finite_number(self.font_size, "LabelStyle.font_size")
        if not (5.0 <= fs <= 48.0):
            raise InvalidInputError(
                f"LabelStyle.font_size must be in [5.0, 48.0], got {self.font_size!r}"
            )
        object.__setattr__(self, "font_size", fs)

        object.__setattr__(self, "bold", _validate_bool(self.bold, "bold"))
        object.__setattr__(self, "italic", _validate_bool(self.italic, "italic"))
        object.__setattr__(
            self,
            "align_with_line",
            _validate_bool(self.align_with_line, "align_with_line"),
        )
        rot = _validate_finite_number(self.rotation, "LabelStyle.rotation")
        if not (-180.0 <= rot <= 180.0):
            raise InvalidInputError(
                f"LabelStyle.rotation must be in [-180.0, 180.0], got {self.rotation!r}"
            )
        object.__setattr__(self, "rotation", rot)
        object.__setattr__(
            self, "offset_x", _validate_finite_number(self.offset_x, "offset_x")
        )
        object.__setattr__(
            self, "offset_y", _validate_finite_number(self.offset_y, "offset_y")
        )
        object.__setattr__(
            self, "show_leader", _validate_bool(self.show_leader, "show_leader")
        )
        object.__setattr__(
            self, "show_value", _validate_bool(self.show_value, "show_value")
        )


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
    label_style: LabelStyle = field(default_factory=LabelStyle)
    end_cap: LineEndStyle = LineEndStyle.BUTT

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

        object.__setattr__(
            self, "line_style", _coerce_enum(self.line_style, LineStyle, "line_style")
        )
        object.__setattr__(self, "color", _validate_rgb_color(self.color, "color"))

        if not isinstance(self.label_style, LabelStyle):
            raise InvalidInputError(
                f"label_style must be a LabelStyle instance, got {self.label_style!r}"
            )
        object.__setattr__(
            self, "end_cap", _coerce_enum(self.end_cap, LineEndStyle, "end_cap")
        )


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
        if len(spec.points) == 2:
            p1, p2 = spec.points
            return (0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y))
        mid_idx = len(spec.points) // 2
        p_mid = spec.points[mid_idx]
        return (p_mid.x, p_mid.y)
    cx = sum(p.x for p in spec.points) / len(spec.points)
    cy = sum(p.y for p in spec.points) / len(spec.points)
    return (cx, cy)


def _normalize_upright_angle(angle_deg: float) -> float:
    """Fold ``angle_deg`` into ``(-90.0, 90.0]`` so aligned text stays upright."""
    ang = ((angle_deg + 180.0) % 360.0) - 180.0
    if ang > 90.0:
        ang -= 180.0
    elif ang <= -90.0:
        ang += 180.0
    return ang


def _primary_polyline_angle_deg(points: Sequence[Point2D]) -> float:
    """Compute an upright orientation angle in degrees for a segment or polyline."""
    n = len(points)
    if n < 2:
        return 0.0
    if n == 2:
        dx = points[1].x - points[0].x
        dy = points[1].y - points[0].y
        if math.hypot(dx, dy) > 1e-6:
            return _normalize_upright_angle(math.degrees(math.atan2(dy, dx)))
        return 0.0
    mid = n // 2
    candidates = [(mid - 1, mid), (mid, min(n - 1, mid + 1))]
    candidates.extend((i, i + 1) for i in range(n - 1))
    for i0, i1 in candidates:
        if 0 <= i0 < n and 0 <= i1 < n and i0 != i1:
            dx = points[i1].x - points[i0].x
            dy = points[i1].y - points[i0].y
            if math.hypot(dx, dy) > 1e-6:
                return _normalize_upright_angle(math.degrees(math.atan2(dy, dx)))
    return 0.0


def _measurement_line_angle_deg(spec: MeasurementSpec) -> float:
    """Return the upright orientation angle associated with ``spec`` for label alignment."""
    if spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE):
        return _primary_polyline_angle_deg(spec.points)
    return 0.0


def effective_label_rotation_deg(
    style: LabelStyle,
    line_angle_deg: float = 0.0,
) -> float:
    """Return effective label rotation: aligned segment angle plus ``style.rotation``."""
    base = _normalize_upright_angle(line_angle_deg) if style.align_with_line else 0.0
    return base + style.rotation


def _format_measurement_display_label(
    spec: MeasurementSpec,
    value: MeasurementValue,
) -> str | None:
    """Compose the visible label text for ``spec``, respecting ``label_style.show_value``."""
    comment = spec.comment.strip() if spec.comment else ""
    if spec.label_style.show_value:
        base_label = (
            spec.label_override if spec.label_override is not None else value.formatted
        )
        return f"{base_label}\n{comment}" if comment else base_label
    return comment if comment else None


@lru_cache(maxsize=8)
def _resolve_styled_font(bold: bool, italic: bool) -> tuple[str, str | None]:
    """Return ``(fontname, fontfile)`` for crisp Unicode rendering with offline fallback."""
    key = (bool(bold), bool(italic))
    for candidate in _STYLED_FONT_CANDIDATES[key]:
        if Path(candidate).is_file():
            suffix = f"{'b' if bold else 'r'}{'i' if italic else 'n'}"
            return (f"pedro_lbl_{suffix}", candidate)
    return (_BASE14_FONT_NAMES[key], None)


@lru_cache(maxsize=8)
def _load_metrics_font(bold: bool, italic: bool) -> pymupdf.Font:
    """Load a cached :class:`pymupdf.Font` matching ``(bold, italic)`` for text metrics."""
    fontname, fontfile = _resolve_styled_font(bold, italic)
    if fontfile is not None:
        return pymupdf.Font(fontfile=fontfile)
    return pymupdf.Font(fontname)


def _border_dash_spec(border_style: LabelBorderStyle, border_width: float) -> str | None:
    """Return a PyMuPDF ``Shape.finish`` dash pattern string for ``border_style``."""
    if border_style is LabelBorderStyle.DASHED:
        dash = max(3.5, border_width * 4.0)
        gap = max(2.5, border_width * 2.5)
        return f"[{dash:.2f} {gap:.2f}] 0"
    if border_style is LabelBorderStyle.DOTTED:
        dot = max(1.2, border_width)
        gap = max(2.0, border_width * 2.2)
        return f"[{dot:.2f} {gap:.2f}] 0"
    return None


def _draw_rounded_rect_path(
    shape: pymupdf.Shape,
    rect: pymupdf.Rect,
    radius: float,
    *,
    bubble_tail: bool = False,
    tail_target_x: float | None = None,
) -> None:
    """Trace a closed rounded rectangle (optionally with a bottom speech-bubble tail)."""
    x0, y0, x1, y1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
    w = max(1.0, x1 - x0)
    h = max(1.0, y1 - y0)
    r = max(0.0, min(radius, w * 0.5, h * 0.5))
    k = r * 0.5522847498

    if r <= 0.1 and not bubble_tail:
        shape.draw_rect(rect)
        return

    # Start at top-left after corner arc and trace clockwise continuously.
    p_tl_e = pymupdf.Point(x0 + r, y0)
    p_tr_s = pymupdf.Point(x1 - r, y0)
    p_tr_e = pymupdf.Point(x1, y0 + r)
    p_br_s = pymupdf.Point(x1, y1 - r)
    p_br_e = pymupdf.Point(x1 - r, y1)
    p_bl_s = pymupdf.Point(x0 + r, y1)
    p_bl_e = pymupdf.Point(x0, y1 - r)
    p_tl_s = pymupdf.Point(x0, y0 + r)

    shape.draw_line(p_tl_e, p_tr_s)
    if r > 0.1:
        shape.draw_bezier(
            p_tr_s,
            pymupdf.Point(x1 - r + k, y0),
            pymupdf.Point(x1, y0 + r - k),
            p_tr_e,
        )
    shape.draw_line(p_tr_e, p_br_s)
    if r > 0.1:
        shape.draw_bezier(
            p_br_s,
            pymupdf.Point(x1, y1 - r + k),
            pymupdf.Point(x1 - r + k, y1),
            p_br_e,
        )

    if bubble_tail:
        cx = 0.5 * (x0 + x1)
        max_tail_w = max(1.5, (w - 2.0 * r) * 0.35)
        tail_w = min(5.0, max_tail_w)
        tail_h = min(6.0, max(3.5, h * 0.35))
        min_bx = x0 + r + tail_w + 1.0
        max_bx = x1 - r - tail_w - 1.0
        if tail_target_x is not None and min_bx <= max_bx:
            base_x = min(max(tail_target_x, min_bx), max_bx)
            lean = max(-tail_w * 0.9, min(tail_w * 0.9, (tail_target_x - base_x) * 0.25))
            tip_x = base_x + lean
        else:
            base_x = cx
            tip_x = cx
        p_t1 = pymupdf.Point(base_x + tail_w, y1)
        p_tip = pymupdf.Point(tip_x, y1 + tail_h)
        p_t2 = pymupdf.Point(base_x - tail_w, y1)
        shape.draw_line(p_br_e, p_t1)
        shape.draw_line(p_t1, p_tip)
        shape.draw_line(p_tip, p_t2)
        shape.draw_line(p_t2, p_bl_s)
    else:
        shape.draw_line(p_br_e, p_bl_s)

    if r > 0.1:
        shape.draw_bezier(
            p_bl_s,
            pymupdf.Point(x0 + r - k, y1),
            pymupdf.Point(x0, y1 - r + k),
            p_bl_e,
        )
    shape.draw_line(p_bl_e, p_tl_s)
    if r > 0.1:
        shape.draw_bezier(
            p_tl_s,
            pymupdf.Point(x0, y0 + r - k),
            pymupdf.Point(x0 + r - k, y0),
            p_tl_e,
        )


def _draw_shape_contour(
    shape: pymupdf.Shape,
    rect: pymupdf.Rect,
    label_shape: LabelShape,
    *,
    is_inner_double: bool = False,
    tail_target_x: float | None = None,
) -> None:
    """Trace ``label_shape`` contour for ``rect`` onto ``shape``."""
    x0, y0, x1, y1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
    w = max(1.0, x1 - x0)
    h = max(1.0, y1 - y0)

    if label_shape is LabelShape.RECT:
        shape.draw_rect(rect)
    elif label_shape is LabelShape.ROUNDED:
        radius = min(5.0, w * 0.25, h * 0.35)
        _draw_rounded_rect_path(shape, rect, radius, bubble_tail=False)
    elif label_shape is LabelShape.PILL:
        radius = min(w * 0.5, h * 0.5)
        _draw_rounded_rect_path(shape, rect, radius, bubble_tail=False)
    elif label_shape is LabelShape.HEXAGON:
        cut = min(h * 0.45, w * 0.22)
        cy = 0.5 * (y0 + y1)
        pts = [
            pymupdf.Point(x0 + cut, y0),
            pymupdf.Point(x1 - cut, y0),
            pymupdf.Point(x1, cy),
            pymupdf.Point(x1 - cut, y1),
            pymupdf.Point(x0 + cut, y1),
            pymupdf.Point(x0, cy),
            pymupdf.Point(x0 + cut, y0),
        ]
        shape.draw_polyline(pts)
    elif label_shape is LabelShape.BUBBLE:
        radius = min(5.0, w * 0.22, h * 0.35)
        _draw_rounded_rect_path(
            shape,
            rect,
            radius,
            bubble_tail=not is_inner_double,
            tail_target_x=tail_target_x,
        )


def _draw_styled_box(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    *,
    label_shape: LabelShape,
    border_style: LabelBorderStyle,
    border_width: float,
    bg_enabled: bool,
    bg_color: tuple[float, float, float],
    bg_opacity: float,
    border_color: tuple[float, float, float],
    opacity: float,
    morph: tuple[pymupdf.Point, pymupdf.Matrix] | None = None,
    tail_target_x: float | None = None,
) -> None:
    """Draw a styled container background and border onto ``page`` using vector shapes."""
    if label_shape is LabelShape.NONE:
        return

    eff_fill_op = max(0.0, min(1.0, bg_opacity * opacity))
    eff_stroke_op = max(0.0, min(1.0, opacity))
    has_fill = bg_enabled and eff_fill_op > 0.001
    has_border = border_style is not LabelBorderStyle.NONE and eff_stroke_op > 0.001

    shape = page.new_shape()

    if label_shape is LabelShape.UNDERLINE_ONLY:
        if has_fill:
            shape.draw_rect(rect)
            shape.finish(
                color=None,
                fill=bg_color,
                fill_opacity=eff_fill_op,
                morph=morph,
            )
        if has_border:
            y_line = float(rect.y1)
            if border_style is LabelBorderStyle.DOUBLE:
                gap = max(2.0, border_width * 1.6)
                stroke_w = max(0.6, border_width * 0.65)
                shape.draw_line(
                    pymupdf.Point(rect.x0, y_line - gap * 0.5),
                    pymupdf.Point(rect.x1, y_line - gap * 0.5),
                )
                shape.finish(
                    color=border_color,
                    fill=None,
                    width=stroke_w,
                    stroke_opacity=eff_stroke_op,
                    closePath=False,
                    morph=morph,
                )
                shape.draw_line(
                    pymupdf.Point(rect.x0, y_line + gap * 0.5),
                    pymupdf.Point(rect.x1, y_line + gap * 0.5),
                )
                shape.finish(
                    color=border_color,
                    fill=None,
                    width=stroke_w,
                    stroke_opacity=eff_stroke_op,
                    closePath=False,
                    morph=morph,
                )
            else:
                dashes = _border_dash_spec(border_style, border_width)
                line_cap = 1 if border_style is LabelBorderStyle.DOTTED else 0
                shape.draw_line(
                    pymupdf.Point(rect.x0, y_line),
                    pymupdf.Point(rect.x1, y_line),
                )
                shape.finish(
                    color=border_color,
                    fill=None,
                    width=border_width,
                    dashes=dashes,
                    lineCap=line_cap,
                    stroke_opacity=eff_stroke_op,
                    closePath=False,
                    morph=morph,
                )
        shape.commit()
        return

    # Closed container shapes: RECT, ROUNDED, PILL, HEXAGON, BUBBLE.
    if has_fill:
        _draw_shape_contour(shape, rect, label_shape, tail_target_x=tail_target_x)
        shape.finish(
            color=None,
            fill=bg_color,
            fill_opacity=eff_fill_op,
            closePath=True,
            morph=morph,
        )

    if has_border:
        if border_style is LabelBorderStyle.DOUBLE:
            gap = max(2.2, border_width * 1.6)
            stroke_w = max(0.6, border_width * 0.65)
            _draw_shape_contour(shape, rect, label_shape, tail_target_x=tail_target_x)
            shape.finish(
                color=border_color,
                fill=None,
                width=stroke_w,
                lineJoin=1,
                stroke_opacity=eff_stroke_op,
                closePath=True,
                morph=morph,
            )
            max_inset = min((rect.width - 4.0) * 0.5, (rect.height - 4.0) * 0.5)
            if max_inset >= 1.0:
                inset = min(gap, max_inset)
                inner_rect = pymupdf.Rect(
                    rect.x0 + inset,
                    rect.y0 + inset,
                    rect.x1 - inset,
                    rect.y1 - inset,
                )
                _draw_shape_contour(shape, inner_rect, label_shape, is_inner_double=True)
                shape.finish(
                    color=border_color,
                    fill=None,
                    width=stroke_w,
                    lineJoin=1,
                    stroke_opacity=eff_stroke_op,
                    closePath=True,
                    morph=morph,
                )
        else:
            dashes = _border_dash_spec(border_style, border_width)
            line_cap = 1 if border_style is LabelBorderStyle.DOTTED else 0
            _draw_shape_contour(shape, rect, label_shape, tail_target_x=tail_target_x)
            shape.finish(
                color=border_color,
                fill=None,
                width=border_width,
                dashes=dashes,
                lineCap=line_cap,
                lineJoin=1,
                stroke_opacity=eff_stroke_op,
                closePath=True,
                morph=morph,
            )

    shape.commit()


def _leader_box_exit_point(
    anchor_x: float,
    anchor_y: float,
    cx: float,
    cy: float,
    half_w: float,
    half_h: float,
    angle_deg: float,
) -> tuple[float, float] | None:
    """Compute where the segment from ``(cx, cy)`` to ``(anchor_x, anchor_y)`` exits the box."""
    dx = anchor_x - cx
    dy = anchor_y - cy
    if math.hypot(dx, dy) <= 1e-6:
        return None
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    # Transform vector into the box's unrotated local frame.
    lx = dx * ca + dy * sa
    ly = -dx * sa + dy * ca
    tx = (half_w / abs(lx)) if abs(lx) > 1e-9 else float("inf")
    ty = (half_h / abs(ly)) if abs(ly) > 1e-9 else float("inf")
    t_exit = min(tx, ty)
    if t_exit >= 1.0:
        return None
    ex_l = lx * t_exit
    ey_l = ly * t_exit
    ex = cx + ex_l * ca - ey_l * sa
    ey = cy + ex_l * sa + ey_l * ca
    return (ex, ey)


def _draw_styled_pdf_label(
    page: pymupdf.Page,
    anchor_x: float,
    anchor_y: float,
    text: str,
    style: LabelStyle,
    line_color: tuple[float, float, float],
    *,
    line_angle_deg: float = 0.0,
    line_width: float = 1.5,
) -> pymupdf.Rect:
    """Render a styled label box, optional leader line, and Unicode text onto ``page``."""
    lines = text.splitlines() or [text]
    fontname, fontfile = _resolve_styled_font(style.bold, style.italic)
    metrics_font = _load_metrics_font(style.bold, style.italic)

    line_widths = [
        float(metrics_font.text_length(line, fontsize=style.font_size)) for line in lines
    ]
    max_line_w = max(line_widths, default=style.font_size)
    line_h = style.font_size * 1.25
    pad_y = max(3.0, style.font_size * 0.32)
    box_h = len(lines) * line_h + 2.0 * pad_y
    extra_x = (
        min(box_h * 0.35, 9.0)
        if style.shape in (LabelShape.PILL, LabelShape.HEXAGON)
        else 0.0
    )
    pad_x = max(6.0, style.font_size * 0.6) + extra_x
    box_w = max(24.0, max_line_w + 2.0 * pad_x)

    align_angle = _normalize_upright_angle(line_angle_deg) if style.align_with_line else 0.0
    angle_deg = effective_label_rotation_deg(style, line_angle_deg)
    has_offset = abs(style.offset_x) > 1e-6 or abs(style.offset_y) > 1e-6

    if style.align_with_line and abs(align_angle) > 1e-3:
        rad = math.radians(align_angle)
        gap = box_h * 0.5 + 6.0
        base_cx = anchor_x + math.sin(rad) * gap
        base_cy = anchor_y - math.cos(rad) * gap
    else:
        base_cx = anchor_x
        base_cy = anchor_y - box_h * 0.5 - 6.0

    cx = base_cx + style.offset_x
    cy = base_cy + style.offset_y

    if not has_offset and abs(angle_deg) <= 1e-3:
        page_rect = page.rect
        min_cx = page_rect.x0 + 2.0 + box_w * 0.5
        max_cx = page_rect.x1 - 2.0 - box_w * 0.5
        min_cy = page_rect.y0 + 2.0 + box_h * 0.5
        max_cy = page_rect.y1 - 2.0 - box_h * 0.5
        if min_cx <= max_cx:
            cx = min(max(cx, min_cx), max_cx)
        if min_cy <= max_cy:
            cy = min(max(cy, min_cy), max_cy)

    rect = pymupdf.Rect(cx - box_w * 0.5, cy - box_h * 0.5, cx + box_w * 0.5, cy + box_h * 0.5)
    pivot = pymupdf.Point(cx, cy)
    # PyMuPDF Matrix rotates counter-clockwise in screen Y-down space; negate angle_deg.
    morph = (pivot, pymupdf.Matrix(-angle_deg)) if abs(angle_deg) > 1e-3 else None

    eff_border_color = style.border_color if style.border_color is not None else line_color
    eff_text_color = style.text_color if style.text_color is not None else line_color

    # 1) Leader line when displaced past threshold.
    if style.show_leader and math.hypot(style.offset_x, style.offset_y) > 18.0:
        exit_pt = _leader_box_exit_point(
            anchor_x,
            anchor_y,
            cx,
            cy,
            box_w * 0.5,
            box_h * 0.5,
            angle_deg,
        )
        if exit_pt is not None:
            leader_shape = page.new_shape()
            leader_w = max(0.8, min(1.5, line_width * 0.8))
            leader_shape.draw_line(
                pymupdf.Point(anchor_x, anchor_y),
                pymupdf.Point(exit_pt[0], exit_pt[1]),
            )
            leader_shape.finish(
                color=eff_border_color,
                fill=None,
                width=leader_w,
                dashes="[4 3] 0",
                stroke_opacity=style.opacity,
                closePath=False,
            )
            leader_shape.draw_circle(pymupdf.Point(anchor_x, anchor_y), 2.0)
            leader_shape.finish(
                color=eff_border_color,
                fill=eff_border_color,
                width=0.5,
                fill_opacity=style.opacity,
                stroke_opacity=style.opacity,
            )
            leader_shape.commit()

    # 2) Styled container background and border.
    tail_target_x: float | None = None
    if style.shape is LabelShape.BUBBLE:
        rad_a = math.radians(angle_deg)
        ca_a, sa_a = math.cos(rad_a), math.sin(rad_a)
        tail_target_x = cx + (anchor_x - cx) * ca_a + (anchor_y - cy) * sa_a
    _draw_styled_box(
        page,
        rect,
        label_shape=style.shape,
        border_style=style.border_style,
        border_width=style.border_width,
        bg_enabled=style.bg_enabled,
        bg_color=style.bg_color,
        bg_opacity=style.bg_opacity,
        border_color=eff_border_color,
        opacity=style.opacity,
        morph=morph,
        tail_target_x=tail_target_x,
    )

    # 3) Centered Unicode text lines.
    asc = float(metrics_font.ascender) * style.font_size
    desc = float(metrics_font.descender) * style.font_size
    text_block_h = len(lines) * line_h
    start_top = cy - text_block_h * 0.5
    text_shape = page.new_shape()
    for idx, (line, lw_pt) in enumerate(zip(lines, line_widths, strict=True)):
        tx = cx - lw_pt * 0.5
        baseline_y = start_top + idx * line_h + 0.5 * (line_h + asc + desc)
        insert_kwargs: dict[str, object] = {
            "fontsize": style.font_size,
            "fontname": fontname,
            "color": eff_text_color,
            "fill_opacity": style.opacity,
            "morph": morph,
        }
        if fontfile is not None:
            insert_kwargs["fontfile"] = fontfile
        text_shape.insert_text(pymupdf.Point(tx, baseline_y), line, **insert_kwargs)  # type: ignore[arg-type]
    text_shape.commit()

    if morph is not None:
        rad = math.radians(angle_deg)
        ca, sa = abs(math.cos(rad)), abs(math.sin(rad))
        rot_w = box_w * ca + box_h * sa
        rot_h = box_w * sa + box_h * ca
        return pymupdf.Rect(
            cx - rot_w * 0.5, cy - rot_h * 0.5, cx + rot_w * 0.5, cy + rot_h * 0.5
        )
    return rect


def _draw_pdf_line_cap(
    page: pymupdf.Page,
    tip: Point2D,
    prev_pt: Point2D,
    cap_style: LineEndStyle,
    *,
    color: tuple[float, float, float],
    line_width: float,
    opacity: float = 1.0,
) -> None:
    """Draw a vector line end-cap marker at ``tip`` oriented away from ``prev_pt``."""
    if cap_style is LineEndStyle.NONE:
        return
    dx = tip.x - prev_pt.x
    dy = tip.y - prev_pt.y
    seg_len = math.hypot(dx, dy)
    if seg_len <= 1e-6:
        return

    ux, uy = dx / seg_len, dy / seg_len
    px, py = -uy, ux
    size = max(7.0, line_width * 4.8)
    eff_op = max(0.0, min(1.0, opacity))
    shape = page.new_shape()

    if cap_style is LineEndStyle.BUTT:
        half = size * 0.65
        shape.draw_line(
            pymupdf.Point(tip.x - px * half, tip.y - py * half),
            pymupdf.Point(tip.x + px * half, tip.y + py * half),
        )
        shape.finish(
            color=color,
            fill=None,
            width=max(1.0, line_width),
            stroke_opacity=eff_op,
            closePath=False,
        )
    elif cap_style is LineEndStyle.CLOSED_ARROW:
        back = size * 1.45
        half_w = size * 0.58
        bx = tip.x - ux * back
        by = tip.y - uy * back
        shape.draw_polyline(
            [
                pymupdf.Point(tip.x, tip.y),
                pymupdf.Point(bx + px * half_w, by + py * half_w),
                pymupdf.Point(bx - px * half_w, by - py * half_w),
                pymupdf.Point(tip.x, tip.y),
            ]
        )
        shape.finish(
            color=color,
            fill=color,
            width=max(0.8, line_width * 0.7),
            lineJoin=1,
            fill_opacity=eff_op,
            stroke_opacity=eff_op,
            closePath=True,
        )
    elif cap_style is LineEndStyle.OPEN_ARROW:
        back = size * 1.4
        half_w = size * 0.58
        bx = tip.x - ux * back
        by = tip.y - uy * back
        shape.draw_polyline(
            [
                pymupdf.Point(bx + px * half_w, by + py * half_w),
                pymupdf.Point(tip.x, tip.y),
                pymupdf.Point(bx - px * half_w, by - py * half_w),
            ]
        )
        shape.finish(
            color=color,
            fill=None,
            width=max(1.0, line_width),
            lineCap=1,
            lineJoin=1,
            stroke_opacity=eff_op,
            closePath=False,
        )
    elif cap_style is LineEndStyle.TICK:
        inv_sqrt2 = 0.7071067811865475
        tx = (ux - px) * inv_sqrt2
        ty = (uy - py) * inv_sqrt2
        half = size * 0.92
        shape.draw_line(
            pymupdf.Point(tip.x - tx * half, tip.y - ty * half),
            pymupdf.Point(tip.x + tx * half, tip.y + ty * half),
        )
        shape.finish(
            color=color,
            fill=None,
            width=max(1.4, line_width * 1.15),
            lineCap=1,
            stroke_opacity=eff_op,
            closePath=False,
        )
    elif cap_style is LineEndStyle.DOT:
        radius = size * 0.44
        shape.draw_circle(pymupdf.Point(tip.x, tip.y), radius)
        shape.finish(
            color=color,
            fill=color,
            width=max(0.6, line_width * 0.5),
            fill_opacity=eff_op,
            stroke_opacity=eff_op,
        )
    elif cap_style is LineEndStyle.DIAMOND:
        rad = size * 0.62
        shape.draw_polyline(
            [
                pymupdf.Point(tip.x + ux * rad, tip.y + uy * rad),
                pymupdf.Point(tip.x + px * rad, tip.y + py * rad),
                pymupdf.Point(tip.x - ux * rad, tip.y - uy * rad),
                pymupdf.Point(tip.x - px * rad, tip.y - py * rad),
                pymupdf.Point(tip.x + ux * rad, tip.y + uy * rad),
            ]
        )
        shape.finish(
            color=color,
            fill=color,
            width=max(0.6, line_width * 0.5),
            lineJoin=1,
            fill_opacity=eff_op,
            stroke_opacity=eff_op,
            closePath=True,
        )

    shape.commit()


def _polyline_end_neighbors(points: Sequence[Point2D]) -> tuple[Point2D | None, Point2D | None]:
    """Return ``(first_distinct_after_start, last_distinct_before_end)`` for cap alignment."""
    if len(points) < 2:
        return (None, None)
    start_ref: Point2D | None = None
    for pt in points[1:]:
        if math.hypot(pt.x - points[0].x, pt.y - points[0].y) > 1e-6:
            start_ref = pt
            break
    end_ref: Point2D | None = None
    for pt in reversed(points[:-1]):
        if math.hypot(points[-1].x - pt.x, points[-1].y - pt.y) > 1e-6:
            end_ref = pt
            break
    return (start_ref, end_ref)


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
            display_label = _format_measurement_display_label(spec, value)
            label_text = (
                spec.label_override if spec.label_override is not None else value.formatted
            )

            content_text = (
                display_label
                if display_label is not None
                else (
                    f"{label_text}\n{spec.comment.strip()}"
                    if spec.comment and spec.comment.strip()
                    else label_text
                )
            )

            if spec.kind is MeasurementKind.DISTANCE:
                p1, p2 = spec.points
                annot = page.add_line_annot((p1.x, p1.y), (p2.x, p2.y))
                pdf_le = _LINE_END_TO_PDF[spec.end_cap]
                annot.set_line_ends(pdf_le, pdf_le)
                cap_fill = spec.color if spec.end_cap in _FILLED_LINE_ENDS else None
                annot.set_colors(stroke=spec.color, fill=cap_fill)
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
                if spec.kind is MeasurementKind.POLYLINE and spec.end_cap is not LineEndStyle.NONE:
                    start_ref, end_ref = _polyline_end_neighbors(spec.points)
                    if start_ref is not None:
                        _draw_pdf_line_cap(
                            page,
                            spec.points[0],
                            start_ref,
                            spec.end_cap,
                            color=spec.color,
                            line_width=spec.line_width,
                            opacity=spec.opacity,
                        )
                    if end_ref is not None:
                        _draw_pdf_line_cap(
                            page,
                            spec.points[-1],
                            end_ref,
                            spec.end_cap,
                            color=spec.color,
                            line_width=spec.line_width,
                            opacity=spec.opacity,
                        )
                annotations_added += 1
            else:
                annot = page.add_polygon_annot([(p.x, p.y) for p in spec.points])
                annot.set_colors(stroke=spec.color, fill=spec.color)
                annot.set_opacity(min(0.22, spec.opacity))
                annot.set_border(**_border_kwargs(spec))
                annot.set_info(title=spec.author, content=content_text)
                annot.update()
                annotations_added += 1

            if display_label is not None:
                ax, ay = _compute_anchor(spec)
                label_rect = _draw_styled_pdf_label(
                    page,
                    ax,
                    ay,
                    display_label,
                    spec.label_style,
                    spec.color,
                    line_angle_deg=_measurement_line_angle_deg(spec),
                    line_width=spec.line_width,
                )
                # Keep a hidden FreeText annotation carrying full label metadata so
                # PDF annotation inspectors and vector flattening stay consistent.
                meta_annot = page.add_freetext_annot(
                    label_rect,
                    "",
                    fontsize=spec.label_style.font_size,
                    fontname="helv",
                    text_color=spec.label_style.text_color or spec.color,
                    fill_color=None,
                    align=pymupdf.TEXT_ALIGN_CENTER,
                )
                meta_annot.set_border(width=0)
                meta_annot.set_opacity(0.0)
                meta_annot.set_flags(
                    meta_annot.flags
                    | pymupdf.PDF_ANNOT_IS_HIDDEN
                    | pymupdf.PDF_ANNOT_IS_NO_VIEW
                )
                meta_annot.set_info(title=spec.author, content=display_label)
                meta_annot.update()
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
