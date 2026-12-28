"""Pure-Python PDF annotation engine (text, callout, arrow, highlight, sticky note)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pymupdf

from pedro_editor.core.exceptions import InvalidInputError, InvalidPageRangeError
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.measure import Point2D
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus


class AnnotationKind(StrEnum):
    """Supported PDF annotation types."""

    TEXT = "text"
    CALLOUT = "callout"
    ARROW = "arrow"
    HIGHLIGHT = "highlight"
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
    rotation: float = 0.0
    opacity: float = 1.0
    author: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.page_number, bool) or self.page_number < 1:
            raise InvalidInputError(f"page_number must be >= 1, got {self.page_number!r}")
        x = _validate_finite(self.x, "x")
        y = _validate_finite(self.y, "y")
        width = _validate_finite(self.width, "width")
        height = _validate_finite(self.height, "height")
        if self.kind in (
            AnnotationKind.TEXT,
            AnnotationKind.CALLOUT,
        ) and (width <= 0.0 or height <= 0.0):
            raise InvalidInputError(f"width and height must be > 0 for {self.kind.value}")
        if (
            self.kind is AnnotationKind.HIGHLIGHT
            and len(self.points) < 2
            and (width <= 0.0 or height <= 0.0)
        ):
            raise InvalidInputError("HIGHLIGHT requires positive width/height or >= 2 points.")
        if self.kind is AnnotationKind.ARROW and len(self.points) != 2:
            raise InvalidInputError("Arrow annotation requires exactly 2 points.")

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
                fill = (
                    (spec.fill_color if spec.fill_color is not None else (1.0, 1.0, 0.92))
                    if spec.bg_opacity > 0.01
                    else None
                )
                rot = (round(spec.rotation / 90.0) * 90) % 360
                fontname = _pdf_font_name(spec.bold, spec.italic)
                align = _pdf_text_align(spec.text_align)
                annot = page.add_freetext_annot(
                    rect,
                    spec.text or " ",
                    fontsize=spec.font_size,
                    fontname=fontname,
                    text_color=spec.color,
                    fill_color=fill,
                    align=align,
                    rotate=rot,
                )
                annot.set_border(width=spec.line_width)
                annot.set_opacity(spec.opacity)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
                applied += 1

            elif spec.kind is AnnotationKind.CALLOUT:
                rect = pymupdf.Rect(spec.x, spec.y, spec.x + spec.width, spec.y + spec.height)
                fill = (
                    (spec.fill_color if spec.fill_color is not None else (1.0, 0.98, 0.85))
                    if spec.bg_opacity > 0.01
                    else None
                )
                fontname = _pdf_font_name(spec.bold, spec.italic)
                align = _pdf_text_align(spec.text_align)
                annot = page.add_freetext_annot(
                    rect,
                    spec.text or " ",
                    fontsize=spec.font_size,
                    fontname=fontname,
                    text_color=spec.color,
                    fill_color=fill,
                    align=align,
                )
                annot.set_border(width=spec.line_width)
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
                annot = page.add_line_annot(p1, p2)
                annot.set_line_ends(
                    pymupdf.PDF_ANNOT_LE_NONE,
                    pymupdf.PDF_ANNOT_LE_CLOSED_ARROW,
                )
                annot.set_colors(stroke=spec.color, fill=spec.color)
                annot.set_border(width=spec.line_width)
                annot.set_opacity(spec.opacity)
                if spec.text:
                    annot.set_info(content=spec.text)
                if spec.author:
                    annot.set_info(title=spec.author)
                annot.update()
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
