"""Permanent PDF redaction engine removing underlying text, vector art, and image pixels."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from pedro_editor.core.exceptions import InvalidInputError, InvalidPageRangeError
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus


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
    vals = [_validate_finite(c, name) for c in color]
    for v in vals:
        if not (0.0 <= v <= 1.0):
            raise InvalidInputError(f"{name} channel must be in [0.0, 1.0], got {v!r}")
    return (vals[0], vals[1], vals[2])


@dataclass(frozen=True)
class RedactionBox:
    """Rectangular region to permanently redact on a 1-based PDF page."""

    page_number: int
    x: float
    y: float
    width: float
    height: float
    fill_color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    overlay_text: str | None = None
    text_color: tuple[float, float, float] = (1.0, 1.0, 1.0)

    def __post_init__(self) -> None:
        if isinstance(self.page_number, bool) or self.page_number < 1:
            raise InvalidInputError(f"page_number must be >= 1, got {self.page_number!r}")
        x = _validate_finite(self.x, "x")
        y = _validate_finite(self.y, "y")
        width = _validate_finite(self.width, "width")
        height = _validate_finite(self.height, "height")
        if width <= 0.0 or height <= 0.0:
            raise InvalidInputError(f"width and height must be > 0, got {width!r}x{height!r}")
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "height", height)
        object.__setattr__(self, "fill_color", _validate_color(self.fill_color, "fill_color"))
        object.__setattr__(self, "text_color", _validate_color(self.text_color, "text_color"))


@dataclass(frozen=True)
class RedactionConfig:
    """Configuration controlling permanent redaction behavior."""

    remove_images: bool = True
    remove_graphics: bool = True
    allow_overwrite: bool = False
    password: str | None = None


def apply_redactions(
    input_path: Path,
    output_path: Path,
    boxes: Sequence[RedactionBox],
    config: RedactionConfig | None = None,
) -> OperationResult:
    """Permanently redact ``boxes`` on a non-destructive copy of ``input_path``."""
    cfg = config or RedactionConfig()
    src = Path(input_path)
    dst = ensure_safe_output_path(Path(output_path), [src], allow_overwrite=cfg.allow_overwrite)

    grouped: dict[int, list[RedactionBox]] = defaultdict(list)
    for box in boxes:
        grouped[box.page_number].append(box)

    images_mode = (
        pymupdf.PDF_REDACT_IMAGE_PIXELS if cfg.remove_images else pymupdf.PDF_REDACT_IMAGE_NONE
    )
    graphics_mode = (
        pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
        if cfg.remove_graphics
        else pymupdf.PDF_REDACT_LINE_ART_NONE
    )

    with open_pdf(src, password=cfg.password) as doc:
        page_count = doc.page_count
        for page_num, page_boxes in grouped.items():
            if page_num > page_count:
                raise InvalidPageRangeError(
                    f"Redaction page {page_num} out of range (1..{page_count})."
                )
            page = doc[page_num - 1]
            for box in page_boxes:
                rect = pymupdf.Rect(box.x, box.y, box.x + box.width, box.y + box.height)
                page.add_redact_annot(
                    rect,
                    text=box.overlay_text or "",
                    fill=box.fill_color,
                    text_color=box.text_color,
                )
            page.apply_redactions(images=images_mode, graphics=graphics_mode)

        with atomic_output_path(dst) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "pages_redacted": len(grouped),
        "boxes_applied": len(boxes),
    }
    return OperationResult(
        operation="apply_redactions",
        input_paths=(src.resolve(),),
        output_paths=(dst,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )
