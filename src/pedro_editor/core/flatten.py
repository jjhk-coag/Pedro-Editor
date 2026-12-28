"""PDF flattening engine (vector and raster modes)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pymupdf

from pedro_editor.core.exceptions import InvalidInputError
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus

MIN_RASTER_DPI = 72
MAX_RASTER_DPI = 600


class FlattenMode(StrEnum):
    """Strategy used to flatten annotations, forms, and optional-content layers."""

    VECTOR = "vector"
    RASTER = "raster"


@dataclass(frozen=True)
class FlattenConfig:
    """Configuration for PDF flattening."""

    mode: FlattenMode = FlattenMode.VECTOR
    flatten_annotations: bool = True
    flatten_widgets: bool = True
    raster_dpi: int = 200
    allow_overwrite: bool = False
    password: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.raster_dpi, bool) or not isinstance(self.raster_dpi, int):
            raise InvalidInputError(
                f"raster_dpi must be an integer between {MIN_RASTER_DPI} and {MAX_RASTER_DPI}, "
                f"got {self.raster_dpi!r}"
            )
        if not (MIN_RASTER_DPI <= self.raster_dpi <= MAX_RASTER_DPI):
            raise InvalidInputError(
                f"raster_dpi must be between {MIN_RASTER_DPI} and {MAX_RASTER_DPI}, "
                f"got {self.raster_dpi}"
            )


def _count_annots_and_widgets(doc: pymupdf.Document) -> tuple[int, int]:
    """Count total annotations and AcroForm widgets across all pages in ``doc``."""
    annot_count = 0
    widget_count = 0
    for page in doc:
        annots = page.annots()
        if annots is not None:
            annot_count += sum(1 for _ in annots)
        widgets = page.widgets()
        if widgets is not None:
            widget_count += sum(1 for _ in widgets)
    return annot_count, widget_count


def flatten_pdf(
    input_pdf: Path,
    output_pdf: Path,
    config: FlattenConfig | None = None,
) -> OperationResult:
    """Flatten annotations, AcroForm widgets, and optional-content layers into static content.

    In ``VECTOR`` mode, annotations/widgets are baked into the page content streams and
    optional-content properties (``/OCProperties``) are stripped if present.
    In ``RASTER`` mode, each page is rendered to a flat PNG image at ``config.raster_dpi``
    and placed onto a fresh page matching the original page dimensions.
    """
    cfg = config if config is not None else FlattenConfig()
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=cfg.allow_overwrite,
    )

    with open_pdf(input_pdf, password=cfg.password) as doc:
        page_count = doc.page_count
        annotations_before, widgets_before = _count_annots_and_widgets(doc)

        if cfg.mode is FlattenMode.VECTOR:
            doc.bake(annots=cfg.flatten_annotations, widgets=cfg.flatten_widgets)
            if doc.get_ocgs():
                doc.xref_set_key(doc.pdf_catalog(), "OCProperties", "null")
            with atomic_output_path(resolved_output) as tmp_path:
                doc.save(tmp_path, garbage=4, deflate=True, clean=True)
        else:
            with pymupdf.open() as out_doc:
                for page in doc:
                    pix = page.get_pixmap(
                        dpi=cfg.raster_dpi,
                        alpha=False,
                        annots=cfg.flatten_annotations,
                    )
                    new_page = out_doc.new_page(
                        width=page.rect.width,
                        height=page.rect.height,
                    )
                    new_page.insert_image(new_page.rect, stream=pix.tobytes("png"))
                with atomic_output_path(resolved_output) as tmp_path:
                    out_doc.save(tmp_path, garbage=4, deflate=True)

    with open_pdf(resolved_output) as check_doc:
        annotations_after, widgets_after = _count_annots_and_widgets(check_doc)

    metrics: dict[str, MetricValue] = {
        "mode": cfg.mode.value,
        "pages": page_count,
        "annotations_before": annotations_before,
        "annotations_after": annotations_after,
        "widgets_before": widgets_before,
        "widgets_after": widgets_after,
        "output_bytes": resolved_output.stat().st_size,
    }

    return OperationResult(
        operation="flatten_pdf",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )
