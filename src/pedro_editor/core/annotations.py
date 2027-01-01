"""Pure-Python PDF annotation engine (text, callout, arrow, highlight, sticky note)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import pymupdf

from pedro_editor.core.exceptions import InvalidInputError, InvalidPageRangeError
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.measure import (
    _FILLED_LINE_ENDS,
    _LINE_END_TO_PDF,
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    LineEndStyle,
    LineStyle,
    Point2D,
    _coerce_enum,
    _draw_pdf_line_cap,
    _draw_styled_box,
    _draw_styled_pdf_label,
    _polyline_end_neighbors,
    _primary_polyline_angle_deg,
)
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus


class AnnotationKind(StrEnum):
    """Supported PDF annotation and vector shape types."""

    TEXT = "text"
    TYPEWRITER = "typewriter"
    CALLOUT = "callout"
    ARROW = "arrow"
    LINE = "line"
    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKETHROUGH = "strikethrough"
    PENCIL = "pencil"
    POLYLINE = "polyline"
    POLYGON = "polygon"
    RECT = "rect"
    ELLIPSE = "ellipse"
    CLOUD = "cloud"
    NOTE = "note"


class TextAlign(StrEnum):
    """Horizontal text alignment for TEXT and CALLOUT annotations."""

    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"
    JUSTIFY = "justify"


def _validate_finite(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidInputError(f"{name} must be a finite number, got {value!r}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise InvalidInputError(f"{name} must be finite, got {value!r}")
    return numeric


def _validate_color(color: tuple[float, float, float], name: str) -> tuple[float, float, float]:
    if len(color) != 3:
        raise InvalidInputError(f"{name} must be an RGB 3-tuple, got {color!r}")
    out: list[float] = []
    for c in color:
        val = _validate_finite(c, name)
        if not (0.0 <= val <= 1.0):
            raise InvalidInputError(f"{name} channel must be in [0.0, 1.0], got {val!r}")
        out.append(val)
    return (out[0], out[1], out[2])


@dataclass(frozen=True)
class AnnotationSpec:
    """Immutable specification for a single PDF annotation."""

    page_number: int
    kind: AnnotationKind
    x: float = 0.0
    y: float = 0.0
    width: float = 120.0
    height: float = 36.0
    text: str = ""
    points: tuple[Point2D, ...] = ()
    anchor: Point2D | None = None
    color: tuple[float, float, float] = (0.85, 0.12, 0.12)
    fill_color: tuple[float, float, float] | None = None
    font_size: float = 12.0
    font_family: str = "Arial"
    bold: bool = False
    italic: bool = False
    underline: bool = False
    text_align: TextAlign = TextAlign.LEFT
    bg_opacity: float = 0.85
    line_width: float = 1.5
    line_style: LineStyle = LineStyle.SOLID
    rotation: float = 0.0
    opacity: float = 1.0
    author: str | None = None
    sides: int = 0
    custom_shape_name: str | None = None
    rich_html: str | None = None
    underline_color: tuple[float, float, float] | None = None
    label_style: LabelStyle = field(default_factory=LabelStyle)
    line_start_cap: LineEndStyle = LineEndStyle.NONE
    line_end_cap: LineEndStyle | None = None

    def effective_line_caps(self) -> tuple[LineEndStyle, LineEndStyle]:
        """Return effective ``(start_cap, end_cap)`` for this annotation."""
        return effective_line_caps(self)

    def __post_init__(self) -> None:
        if self.underline_color is not None:
            _validate_color(self.underline_color, "underline_color")
        if isinstance(self.page_number, bool) or self.page_number < 1:
            raise InvalidInputError(f"page_number must be >= 1, got {self.page_number!r}")
        x = _validate_finite(self.x, "x")
        y = _validate_finite(self.y, "y")
        width = _validate_finite(self.width, "width")
        height = _validate_finite(self.height, "height")
        if self.kind in (
            AnnotationKind.TEXT,
            AnnotationKind.TYPEWRITER,
            AnnotationKind.CALLOUT,
            AnnotationKind.RECT,
            AnnotationKind.ELLIPSE,
        ) and (width <= 0.0 or height <= 0.0):
            raise InvalidInputError(f"width and height must be > 0 for {self.kind.value}")
        if (
            self.kind in (
                AnnotationKind.HIGHLIGHT,
                AnnotationKind.UNDERLINE,
                AnnotationKind.STRIKETHROUGH,
            )
            and len(self.points) < 2
            and (width <= 0.0 or height <= 0.0)
        ):
            raise InvalidInputError(
                f"{self.kind.value} requires positive width/height or >= 2 points."
            )
        if self.kind in (AnnotationKind.ARROW, AnnotationKind.LINE) and len(self.points) != 2:
            raise InvalidInputError(f"{self.kind.value} annotation requires exactly 2 points.")
        if self.kind in (AnnotationKind.PENCIL, AnnotationKind.POLYLINE) and len(self.points) < 2:
            raise InvalidInputError(f"{self.kind.value} requires at least 2 points.")
        if (
            self.kind in (AnnotationKind.POLYGON, AnnotationKind.CLOUD)
            and len(self.points) < 3
            and (width <= 0.0 or height <= 0.0)
        ):
            raise InvalidInputError(
                f"{self.kind.value} requires at least 3 points or positive width/height."
            )

        font_size = _validate_finite(self.font_size, "font_size")
        if font_size <= 0.0:
            raise InvalidInputError(f"font_size must be > 0, got {font_size!r}")
        line_width = _validate_finite(self.line_width, "line_width")
        if line_width <= 0.0:
            raise InvalidInputError(f"line_width must be > 0, got {line_width!r}")
        rotation = _validate_finite(self.rotation, "rotation")
        opacity = _validate_finite(self.opacity, "opacity")
        if not (0.0 <= opacity <= 1.0):
            raise InvalidInputError(f"opacity must be in [0.0, 1.0], got {opacity!r}")
        bg_opacity = _validate_finite(self.bg_opacity, "bg_opacity")
        if not (0.0 <= bg_opacity <= 1.0):
            raise InvalidInputError(f"bg_opacity must be in [0.0, 1.0], got {bg_opacity!r}")
        if isinstance(self.text_align, str) and not isinstance(self.text_align, TextAlign):
            object.__setattr__(self, "text_align", TextAlign(self.text_align))
        object.__setattr__(
            self, "line_style", _coerce_enum(self.line_style, LineStyle, "line_style")
        )

        if not isinstance(self.label_style, LabelStyle):
            raise InvalidInputError(
                f"label_style must be a LabelStyle instance, got {self.label_style!r}"
            )
        object.__setattr__(
            self,
            "line_start_cap",
            _coerce_enum(self.line_start_cap, LineEndStyle, "line_start_cap"),
        )
        if self.line_end_cap is not None:
            object.__setattr__(
                self,
                "line_end_cap",
                _coerce_enum(self.line_end_cap, LineEndStyle, "line_end_cap"),
            )

        color = _validate_color(self.color, "color")
        fill_color = (
            _validate_color(self.fill_color, "fill_color") if self.fill_color is not None else None
        )

        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "height", height)
        object.__setattr__(self, "font_size", font_size)
        object.__setattr__(self, "bg_opacity", bg_opacity)
        object.__setattr__(self, "line_width", line_width)
        object.__setattr__(self, "rotation", rotation)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "color", color)
        object.__setattr__(self, "fill_color", fill_color)


def effective_line_caps(spec: AnnotationSpec) -> tuple[LineEndStyle, LineEndStyle]:
    """Return effective ``(start_cap, end_cap)`` for ``spec``.

    When ``spec.line_end_cap`` is ``None``, defaults to ``LineEndStyle.CLOSED_ARROW`` for
    :attr:`AnnotationKind.ARROW` and ``LineEndStyle.NONE`` for ``LINE``/``POLYLINE``.
    """
    start_cap = spec.line_start_cap
    if spec.line_end_cap is not None:
        end_cap = spec.line_end_cap
    elif spec.kind is AnnotationKind.ARROW:
        end_cap = LineEndStyle.CLOSED_ARROW
    else:
        end_cap = LineEndStyle.NONE
    return (start_cap, end_cap)


def _line_caption_anchor(points: Sequence[Point2D]) -> tuple[float, float]:
    """Compute a midpoint anchor for placing a line, arrow, or polyline caption."""
    if len(points) == 2:
        return (0.5 * (points[0].x + points[1].x), 0.5 * (points[0].y + points[1].y))
    mid = points[len(points) // 2]
    return (mid.x, mid.y)


def _has_custom_box_style(style: LabelStyle) -> bool:
    """Return True when ``style`` customizes shape, border style/color, or disables fill."""
    return (
        style.shape is not LabelShape.RECT
        or style.border_style is not LabelBorderStyle.SOLID
        or style.border_color is not None
        or not style.bg_enabled
    )


def _inset_text_rect_for_shape(rect: pymupdf.Rect, style: LabelStyle) -> pymupdf.Rect:
    """Return a padded inner rectangle so text stays cleanly inside custom box shapes."""
    w, h = float(rect.width), float(rect.height)
    pad_y = 4.0
    if style.shape is LabelShape.HEXAGON:
        pad_x = min(h * 0.45, w * 0.22) + 4.0
    elif style.shape is LabelShape.PILL:
        pad_x = min(h * 0.35, w * 0.2) + 4.0
    else:
        pad_x = 5.0
    if style.border_style is LabelBorderStyle.DOUBLE:
        pad_x += 2.5
        pad_y += 2.0
    max_px = max(0.0, (w - 8.0) * 0.5)
    max_py = max(0.0, (h - 8.0) * 0.5)
    px = min(pad_x, max_px)
    py = min(pad_y, max_py)
    return pymupdf.Rect(rect.x0 + px, rect.y0 + py, rect.x1 - px, rect.y1 - py)


def _pdf_font_name(bold: bool, italic: bool) -> str:
    if bold and italic:
        return "hebi"
    if bold:
        return "hebo"
    if italic:
        return "heit"
    return "helv"


def _pdf_text_align(align: TextAlign) -> int:
    mapping = {
        TextAlign.LEFT: pymupdf.TEXT_ALIGN_LEFT,
        TextAlign.CENTER: pymupdf.TEXT_ALIGN_CENTER,
        TextAlign.RIGHT: pymupdf.TEXT_ALIGN_RIGHT,
        TextAlign.JUSTIFY: pymupdf.TEXT_ALIGN_JUSTIFY,
    }
    return mapping.get(align, pymupdf.TEXT_ALIGN_LEFT)


def _rotate_pt(cx: float, cy: float, px: float, py: float, rotation_deg: float) -> Point2D:
    if abs(rotation_deg) < 1e-6:
        return Point2D(px, py)
    rad = math.radians(rotation_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    dx, dy = px - cx, py - cy
    return Point2D(cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)


def rect_box_corners(
    x: float,
    y: float,
    width: float,
    height: float,
    rotation_deg: float = 0.0,
) -> tuple[Point2D, ...]:
    """Return the 4 rotated corner points of a rectangle."""
    cx, cy = x + width * 0.5, y + height * 0.5
    raw = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
    return tuple(_rotate_pt(cx, cy, px, py, rotation_deg) for px, py in raw)


def regular_polygon_points(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    sides: int,
    rotation_deg: float = 0.0,
) -> tuple[Point2D, ...]:
    """Generate vertices of a regular ``sides``-gon inscribed in an ellipse."""
    n = max(3, int(sides))
    pts: list[Point2D] = []
    for i in range(n):
        ang = math.radians(-90.0 + rotation_deg + (360.0 * i) / n)
        pts.append(Point2D(cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    return tuple(pts)


def ellipse_polygon_points(
    x: float,
    y: float,
    width: float,
    height: float,
    rotation_deg: float = 0.0,
    segments: int = 36,
) -> tuple[Point2D, ...]:
    """Approximate a rotated ellipse as a closed polygon for PDF export."""
    cx, cy = x + width * 0.5, y + height * 0.5
    rx, ry = width * 0.5, height * 0.5
    n = max(12, int(segments))
    pts: list[Point2D] = []
    for i in range(n):
        ang = 2.0 * math.pi * i / n
        pts.append(
            _rotate_pt(cx, cy, cx + rx * math.cos(ang), cy + ry * math.sin(ang), rotation_deg)
        )
    return tuple(pts)


def build_revision_cloud_points(
    vertices: Sequence[Point2D],
    *,
    arc_span: float = 16.0,
) -> tuple[Point2D, ...]:
    """Replace each edge of a closed polygon with outward-bulging revision cloud scallops."""
    n = len(vertices)
    if n < 3:
        return tuple(vertices)
    # Determine winding via signed area so scallops always bulge outward.
    signed_area = 0.0
    for i in range(n):
        p0, p1 = vertices[i], vertices[(i + 1) % n]
        signed_area += p0.x * p1.y - p1.x * p0.y
    sign = 1.0 if signed_area >= 0.0 else -1.0

    span = max(8.0, float(arc_span))
    out: list[Point2D] = []
    sub_steps = 5
    for i in range(n):
        p0, p1 = vertices[i], vertices[(i + 1) % n]
        dx, dy = p1.x - p0.x, p1.y - p0.y
        edge_len = math.hypot(dx, dy)
        if edge_len < 1e-3:
            continue
        count = max(1, round(edge_len / span))
        step_x, step_y = dx / count, dy / count
        chord = edge_len / count
        radius = chord * 0.5
        nx, ny = (dy / edge_len) * sign, (-dx / edge_len) * sign
        for c in range(count):
            sx, sy = p0.x + step_x * c, p0.y + step_y * c
            for s in range(sub_steps):
                t = s / sub_steps
                bulge = math.sin(t * math.pi) * radius
                out.append(Point2D(sx + step_x * t + nx * bulge, sy + step_y * t + ny * bulge))
    return tuple(out) if len(out) >= 3 else tuple(vertices)


def normalize_custom_shape_points(
    points: Sequence[Point2D],
) -> tuple[tuple[float, float], ...]:
    """Normalize a list of points into ``[0.0, 1.0] x [0.0, 1.0]`` coordinates."""
    if not points:
        return ()
    min_x = min(p.x for p in points)
    max_x = max(p.x for p in points)
    min_y = min(p.y for p in points)
    max_y = max(p.y for p in points)
    span_x = max(1e-6, max_x - min_x)
    span_y = max(1e-6, max_y - min_y)
    return tuple(((p.x - min_x) / span_x, (p.y - min_y) / span_y) for p in points)


def instantiate_custom_shape_points(
    norm_points: Sequence[tuple[float, float]],
    x: float,
    y: float,
    width: float,
    height: float,
) -> tuple[Point2D, ...]:
    """Map normalized ``[0..1]`` shape coordinates onto a target page rectangle."""
    return tuple(Point2D(x + nx * width, y + ny * height) for nx, ny in norm_points)


def _annot_border_kwargs(spec: AnnotationSpec) -> dict[str, object]:
    if spec.line_style is LineStyle.DASHED:
        return {"width": spec.line_width, "dashes": [6, 4]}
    if spec.line_style is LineStyle.DOTTED:
        return {"width": spec.line_width, "dashes": [2, 3]}
    return {"width": spec.line_width}


def _nearest_box_edge_point(rect: pymupdf.Rect, anchor: Point2D) -> pymupdf.Point:
    cx = (rect.x0 + rect.x1) * 0.5
    cy = (rect.y0 + rect.y1) * 0.5
    dx = anchor.x - cx
    dy = anchor.y - cy
    if abs(dx) >= abs(dy):
        ex = rect.x1 if dx >= 0 else rect.x0
        return pymupdf.Point(ex, cy)
    ey = rect.y1 if dy >= 0 else rect.y0
    return pymupdf.Point(cx, ey)


def apply_annotations(
    input_path: Path,
    output_path: Path,
    annotations: Sequence[AnnotationSpec],
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Write ``annotations`` as real PDF annotations to a non-destructive copy."""
    src = Path(input_path)
    dst = ensure_safe_output_path(Path(output_path), [src], allow_overwrite=allow_overwrite)

    applied = 0
    pages_touched: set[int] = set()

    with open_pdf(src, password=password) as doc:
        page_count = doc.page_count
        for spec in annotations:
            if spec.page_number > page_count:
                raise InvalidPageRangeError(
                    f"Annotation page {spec.page_number} out of range (1..{page_count})."
                )
            page = doc[spec.page_number - 1]
            pages_touched.add(spec.page_number)

            if spec.kind is AnnotationKind.TEXT:
                rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                default_fill = spec.fill_color if spec.fill_color is not None else (1.0, 1.0, 0.92)
                custom_box = _has_custom_box_style(spec.label_style)
                rot = (round(spec.rotation / 90.0) * 90) % 360
                fontname = _pdf_font_name(spec.bold, spec.italic)
                align = _pdf_text_align(spec.text_align)
                if custom_box:
                    cx = 0.5 * (rect.x0 + rect.x1)
                    cy = 0.5 * (rect.y0 + rect.y1)
                    morph = (
                        (pymupdf.Point(cx, cy), pymupdf.Matrix(-spec.rotation))
                        if abs(spec.rotation) > 1e-3
                        else None
                    )
                    _draw_styled_box(
                        page,
                        rect,
                        label_shape=spec.label_style.shape,
                        border_style=spec.label_style.border_style,
                        border_width=spec.line_width,
                        bg_enabled=spec.label_style.bg_enabled and spec.bg_opacity > 0.01,
                        bg_color=default_fill,
                        bg_opacity=spec.bg_opacity,
                        border_color=spec.label_style.border_color or spec.color,
                        opacity=spec.opacity,
                        morph=morph,
                    )
                    fill = None
                    text_rect = _inset_text_rect_for_shape(rect, spec.label_style)
                else:
                    fill = default_fill if spec.bg_opacity > 0.01 else None
                    text_rect = rect
                annot = page.add_freetext_annot(
                    text_rect,
                    spec.text or " ",
                    fontsize=spec.font_size,
                    fontname=fontname,
                    text_color=spec.color,
                    fill_color=fill,
                    align=align,
                    rotate=rot,
                )
                annot.set_border(width=0 if custom_box else spec.line_width)
                annot.set_opacity(spec.opacity)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.CALLOUT:
                rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                default_fill = (
                    spec.fill_color if spec.fill_color is not None else (1.0, 0.98, 0.85)
                )
                custom_box = _has_custom_box_style(spec.label_style)
                fontname = _pdf_font_name(spec.bold, spec.italic)
                align = _pdf_text_align(spec.text_align)
                if spec.rich_html and hasattr(page, "insert_htmlbox"):
                    if custom_box:
                        _draw_styled_box(
                            page,
                            rect,
                            label_shape=spec.label_style.shape,
                            border_style=spec.label_style.border_style,
                            border_width=spec.line_width,
                            bg_enabled=spec.label_style.bg_enabled and spec.bg_opacity > 0.01,
                            bg_color=default_fill,
                            bg_opacity=spec.bg_opacity,
                            border_color=spec.label_style.border_color or spec.color,
                            opacity=spec.opacity,
                        )
                    elif spec.bg_opacity > 0.01:
                        page.draw_rect(
                            rect, color=spec.color, fill=default_fill, width=spec.line_width
                        )
                    page.insert_htmlbox(rect, spec.rich_html)
                    applied += 1
                    continue
                if custom_box:
                    _draw_styled_box(
                        page,
                        rect,
                        label_shape=spec.label_style.shape,
                        border_style=spec.label_style.border_style,
                        border_width=spec.line_width,
                        bg_enabled=spec.label_style.bg_enabled and spec.bg_opacity > 0.01,
                        bg_color=default_fill,
                        bg_opacity=spec.bg_opacity,
                        border_color=spec.label_style.border_color or spec.color,
                        opacity=spec.opacity,
                    )
                    fill = None
                    text_rect = _inset_text_rect_for_shape(rect, spec.label_style)
                else:
                    fill = default_fill if spec.bg_opacity > 0.01 else None
                    text_rect = rect
                annot = page.add_freetext_annot(
                    text_rect,
                    spec.text or " ",
                    fontsize=spec.font_size,
                    fontname=fontname,
                    text_color=spec.color,
                    fill_color=fill,
                    align=align,
                )
                annot.set_border(width=0 if custom_box else spec.line_width)
                annot.set_opacity(spec.opacity)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                if spec.anchor is not None:
                    start_pt = pymupdf.Point(spec.anchor.x, spec.anchor.y)
                    end_pt = _nearest_box_edge_point(rect, spec.anchor)
                    leader = page.add_line_annot(start_pt, end_pt)
                    leader.set_line_ends(
                        pymupdf.PDF_ANNOT_LE_OPEN_ARROW,
                        pymupdf.PDF_ANNOT_LE_NONE,
                    )
                    leader.set_colors(stroke=spec.color)
                    leader.set_border(width=spec.line_width)
                    leader.set_opacity(spec.opacity)
                    leader.update()
                applied += 1

            elif spec.kind is AnnotationKind.ARROW:
                p1 = pymupdf.Point(spec.points[0].x, spec.points[0].y)
                p2 = pymupdf.Point(spec.points[1].x, spec.points[1].y)
                start_cap, end_cap = effective_line_caps(spec)
                annot = page.add_line_annot(p1, p2)
                annot.set_line_ends(_LINE_END_TO_PDF[start_cap], _LINE_END_TO_PDF[end_cap])
                cap_fill = (
                    spec.color
                    if (start_cap in _FILLED_LINE_ENDS or end_cap in _FILLED_LINE_ENDS)
                    else None
                )
                annot.set_colors(stroke=spec.color, fill=cap_fill)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                if spec.text.strip():
                    ax, ay = _line_caption_anchor(spec.points)
                    _draw_styled_pdf_label(
                        page,
                        ax,
                        ay,
                        spec.text.strip(),
                        spec.label_style,
                        spec.color,
                        line_angle_deg=_primary_polyline_angle_deg(spec.points),
                        line_width=spec.line_width,
                    )
                applied += 1

            elif spec.kind is AnnotationKind.HIGHLIGHT:
                fill = spec.fill_color if spec.fill_color is not None else (1.0, 0.92, 0.2)
                if len(spec.points) >= 2:
                    stroke_pts = [[(p.x, p.y) for p in spec.points]]
                    annot = page.add_ink_annot(stroke_pts)
                    annot.set_colors(stroke=fill)
                    annot.set_border(width=spec.line_width)
                else:
                    rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                    annot = page.add_rect_annot(rect)
                    annot.set_colors(stroke=None, fill=fill)
                    annot.set_border(width=0)
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.TYPEWRITER:
                rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                rot = (round(spec.rotation / 90.0) * 90) % 360
                fontname = _pdf_font_name(spec.bold, spec.italic)
                align = _pdf_text_align(spec.text_align)
                annot = page.add_freetext_annot(
                    rect,
                    spec.text or " ",
                    fontsize=spec.font_size,
                    fontname=fontname,
                    text_color=spec.color,
                    fill_color=None,
                    align=align,
                    rotate=rot,
                )
                annot.set_border(width=0)
                annot.set_opacity(spec.opacity)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.LINE:
                p1 = pymupdf.Point(spec.points[0].x, spec.points[0].y)
                p2 = pymupdf.Point(spec.points[1].x, spec.points[1].y)
                start_cap, end_cap = effective_line_caps(spec)
                annot = page.add_line_annot(p1, p2)
                annot.set_line_ends(_LINE_END_TO_PDF[start_cap], _LINE_END_TO_PDF[end_cap])
                cap_fill = (
                    spec.color
                    if (start_cap in _FILLED_LINE_ENDS or end_cap in _FILLED_LINE_ENDS)
                    else None
                )
                annot.set_colors(stroke=spec.color, fill=cap_fill)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                if spec.text.strip():
                    ax, ay = _line_caption_anchor(spec.points)
                    _draw_styled_pdf_label(
                        page,
                        ax,
                        ay,
                        spec.text.strip(),
                        spec.label_style,
                        spec.color,
                        line_angle_deg=_primary_polyline_angle_deg(spec.points),
                        line_width=spec.line_width,
                    )
                applied += 1

            elif spec.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH):
                if len(spec.points) == 2:
                    p1 = pymupdf.Point(spec.points[0].x, spec.points[0].y)
                    p2 = pymupdf.Point(spec.points[1].x, spec.points[1].y)
                    annot = page.add_line_annot(p1, p2)
                    annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_NONE)
                    annot.set_colors(stroke=spec.color)
                    annot.set_border(width=spec.line_width)
                else:
                    rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                    if spec.kind is AnnotationKind.UNDERLINE:
                        annot = page.add_underline_annot(rect)
                    else:
                        annot = page.add_strikeout_annot(rect)
                    annot.set_colors(stroke=spec.color)
                annot.set_opacity(spec.opacity)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.PENCIL:
                stroke_pts = [[(p.x, p.y) for p in spec.points]]
                annot = page.add_ink_annot(stroke_pts)
                annot.set_colors(stroke=spec.color)
                annot.set_border(width=spec.line_width)
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.POLYLINE:
                annot = page.add_polyline_annot([(p.x, p.y) for p in spec.points])
                annot.set_colors(stroke=spec.color)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                start_cap, end_cap = effective_line_caps(spec)
                if start_cap is not LineEndStyle.NONE or end_cap is not LineEndStyle.NONE:
                    start_ref, end_ref = _polyline_end_neighbors(spec.points)
                    if start_cap is not LineEndStyle.NONE and start_ref is not None:
                        _draw_pdf_line_cap(
                            page,
                            spec.points[0],
                            start_ref,
                            start_cap,
                            color=spec.color,
                            line_width=spec.line_width,
                            opacity=spec.opacity,
                        )
                    if end_cap is not LineEndStyle.NONE and end_ref is not None:
                        _draw_pdf_line_cap(
                            page,
                            spec.points[-1],
                            end_ref,
                            end_cap,
                            color=spec.color,
                            line_width=spec.line_width,
                            opacity=spec.opacity,
                        )
                if spec.text.strip():
                    ax, ay = _line_caption_anchor(spec.points)
                    _draw_styled_pdf_label(
                        page,
                        ax,
                        ay,
                        spec.text.strip(),
                        spec.label_style,
                        spec.color,
                        line_angle_deg=_primary_polyline_angle_deg(spec.points),
                        line_width=spec.line_width,
                    )
                applied += 1

            elif spec.kind is AnnotationKind.RECT:
                fill = spec.fill_color if (spec.fill_color and spec.bg_opacity > 0.01) else None
                if abs(spec.rotation) < 1e-3:
                    rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                    annot = page.add_rect_annot(rect)
                else:
                    corners = rect_box_corners(
                        spec.x, spec.y, spec.width, spec.height, spec.rotation
                    )
                    annot = page.add_polygon_annot([(p.x, p.y) for p in corners])
                annot.set_colors(stroke=spec.color, fill=fill)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.ELLIPSE:
                fill = spec.fill_color if (spec.fill_color and spec.bg_opacity > 0.01) else None
                if abs(spec.rotation) < 1e-3:
                    rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                    annot = page.add_circle_annot(rect)
                else:
                    pts = ellipse_polygon_points(
                        spec.x, spec.y, spec.width, spec.height, spec.rotation
                    )
                    annot = page.add_polygon_annot([(p.x, p.y) for p in pts])
                annot.set_colors(stroke=spec.color, fill=fill)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.POLYGON:
                fill = spec.fill_color if (spec.fill_color and spec.bg_opacity > 0.01) else None
                if len(spec.points) >= 3:
                    poly_pts = spec.points
                elif spec.sides >= 3:
                    poly_pts = regular_polygon_points(
                        spec.x + spec.width * 0.5,
                        spec.y + spec.height * 0.5,
                        spec.width * 0.5,
                        spec.height * 0.5,
                        spec.sides,
                        spec.rotation,
                    )
                else:
                    poly_pts = rect_box_corners(
                        spec.x, spec.y, spec.width, spec.height, spec.rotation
                    )
                annot = page.add_polygon_annot([(p.x, p.y) for p in poly_pts])
                annot.set_colors(stroke=spec.color, fill=fill)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.CLOUD:
                fill = spec.fill_color if (spec.fill_color and spec.bg_opacity > 0.01) else None
                base_verts = (
                    spec.points
                    if len(spec.points) >= 3
                    else rect_box_corners(spec.x, spec.y, spec.width, spec.height, spec.rotation)
                )
                scallops = build_revision_cloud_points(base_verts)
                annot = page.add_polygon_annot([(p.x, p.y) for p in scallops])
                annot.set_colors(stroke=spec.color, fill=fill)
                annot.set_border(**_annot_border_kwargs(spec))
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.NOTE:
                pt = pymupdf.Point(spec.x, spec.y)
                annot = page.add_text_annot(pt, spec.text or "Note", icon="Note")
                annot.set_colors(stroke=spec.color)
                annot.set_opacity(spec.opacity)
                annot.set_info(title=spec.author or "Pedro-Editor")
                annot.update()
                applied += 1

        with atomic_output_path(dst) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "annotations_applied": applied,
        "pages_annotated": len(pages_touched),
    }
    return OperationResult(
        operation="apply_annotations",
        input_paths=(src.resolve(),),
        output_paths=(dst,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )
