"""Page extraction, deletion, and noise-tolerant blank-page detection/removal."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image

from pedro_editor.core.exceptions import EmptyPdfError, InvalidInputError
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import OperationResult, OperationStatus


@dataclass
class BlankDetectionConfig:
    """Configuration for noise-tolerant grayscale blank-page detection."""

    white_threshold: int = 240
    max_ink_ratio: float = 0.005
    margin_ratio: float = 0.04
    render_dpi: int = 72
    password: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.white_threshold, bool) or not (100 <= self.white_threshold <= 254):
            raise InvalidInputError(
                f"white_threshold must be between 100 and 254, got {self.white_threshold!r}"
            )
        if isinstance(self.max_ink_ratio, bool) or not (0.0 <= self.max_ink_ratio <= 0.5):
            raise InvalidInputError(
                f"max_ink_ratio must be between 0.0 and 0.5, got {self.max_ink_ratio!r}"
            )
        if isinstance(self.margin_ratio, bool) or not (0.0 <= self.margin_ratio < 0.25):
            raise InvalidInputError(
                f"margin_ratio must be in [0.0, 0.25), got {self.margin_ratio!r}"
            )
        if isinstance(self.render_dpi, bool) or not (36 <= self.render_dpi <= 300):
            raise InvalidInputError(
                f"render_dpi must be between 36 and 300, got {self.render_dpi!r}"
            )


@dataclass(frozen=True)
class BlankPageInfo:
    """Blank-page analysis result for a single page."""

    page_number: int
    page_index: int
    ink_ratio: float
    is_blank: bool


def detect_blank_pages(
    input_pdf: Path,
    config: BlankDetectionConfig | None = None,
) -> list[BlankPageInfo]:
    """Analyze every page of a PDF and classify whether it is blank.

    Pages are rendered to grayscale (including annotations so review comments are
    preserved) and cropped by ``margin_ratio`` on all four edges to ignore dark
    scanner shadows. Pixel ink ratio is computed from the Pillow histogram with
    zero external numeric dependencies.
    """
    cfg = config if config is not None else BlankDetectionConfig()
    results: list[BlankPageInfo] = []

    with open_pdf(input_pdf, password=cfg.password) as doc:
        for idx, page in enumerate(doc):
            pix = page.get_pixmap(
                dpi=cfg.render_dpi,
                colorspace=pymupdf.csGRAY,
                alpha=False,
                annots=True,
            )
            with Image.frombytes("L", (pix.width, pix.height), pix.samples) as img:
                margin_x = int(img.width * cfg.margin_ratio)
                margin_y = int(img.height * cfg.margin_ratio)
                left = min(margin_x, max(0, (img.width - 1) // 2))
                right = max(left + 1, img.width - margin_x)
                top = min(margin_y, max(0, (img.height - 1) // 2))
                bottom = max(top + 1, img.height - margin_y)

                with img.crop((left, top, right, bottom)) as cropped:
                    hist = cropped.histogram()
                    total_pixels = cropped.width * cropped.height

            ink_ratio = sum(hist[: cfg.white_threshold]) / total_pixels if total_pixels > 0 else 0.0
            has_annotations = page.first_annot is not None
            results.append(
                BlankPageInfo(
                    page_number=idx + 1,
                    page_index=idx,
                    ink_ratio=ink_ratio,
                    is_blank=(not has_annotations) and (ink_ratio <= cfg.max_ink_ratio),
                )
            )

    return results


def extract_pages(
    input_pdf: Path,
    output_pdf: Path,
    page_spec: str,
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Extract selected 1-based pages from ``input_pdf`` into a new PDF."""
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=allow_overwrite,
    )

    with (
        atomic_output_path(resolved_output) as tmp_path,
        open_pdf(input_pdf, password=password) as src_doc,
        pymupdf.open() as out_doc,
    ):
        source_pages = src_doc.page_count
        indices = parse_page_range(page_spec, source_pages)
        for idx in indices:
            out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
        out_doc.save(tmp_path, garbage=4, deflate=True)

    return OperationResult(
        operation="extract_pages",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics={
            "source_pages": source_pages,
            "extracted_pages": len(indices),
            "output_bytes": resolved_output.stat().st_size,
        },
    )


def delete_pages(
    input_pdf: Path,
    output_pdf: Path,
    page_spec: str,
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Write a copy of ``input_pdf`` with the specified 1-based pages removed."""
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=allow_overwrite,
    )

    with (
        atomic_output_path(resolved_output) as tmp_path,
        open_pdf(input_pdf, password=password) as src_doc,
        pymupdf.open() as out_doc,
    ):
        source_pages = src_doc.page_count
        to_delete = set(parse_page_range(page_spec, source_pages))
        remaining = [i for i in range(source_pages) if i not in to_delete]
        if not remaining:
            raise EmptyPdfError("Cannot delete all pages from a PDF.")

        for idx in remaining:
            out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
        out_doc.save(tmp_path, garbage=4, deflate=True)

    return OperationResult(
        operation="delete_pages",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics={
            "source_pages": source_pages,
            "deleted_pages": len(to_delete),
            "remaining_pages": len(remaining),
            "output_bytes": resolved_output.stat().st_size,
        },
    )


def create_blank_pdf(
    output_path: Path,
    *,
    width_pt: float = 595.28,
    height_pt: float = 841.89,
    page_count: int = 1,
    allow_overwrite: bool = False,
) -> OperationResult:
    """Create a new blank PDF document with the given page dimensions and count."""
    if isinstance(width_pt, bool) or width_pt <= 0:
        raise InvalidInputError(f"width_pt must be positive, got {width_pt!r}.")
    if isinstance(height_pt, bool) or height_pt <= 0:
        raise InvalidInputError(f"height_pt must be positive, got {height_pt!r}.")
    if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count < 1:
        raise InvalidInputError(f"page_count must be an integer >= 1, got {page_count!r}.")

    resolved_output = ensure_safe_output_path(
        output_path,
        [],
        allow_overwrite=allow_overwrite,
    )
    resolved_output.parent.mkdir(parents=True, exist_ok=True)

    with atomic_output_path(resolved_output) as tmp_path, pymupdf.open() as doc:
        for _ in range(page_count):
            doc.new_page(width=float(width_pt), height=float(height_pt))
        doc.save(tmp_path, garbage=4, deflate=True)

    return OperationResult(
        operation="create_blank_pdf",
        input_paths=(),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics={
            "pages": page_count,
            "width_pt": round(float(width_pt), 2),
            "height_pt": round(float(height_pt), 2),
            "output_bytes": resolved_output.stat().st_size,
        },
    )


def remove_blank_pages(
    input_pdf: Path,
    output_pdf: Path,
    config: BlankDetectionConfig | None = None,
    *,
    allow_overwrite: bool = False,
) -> OperationResult:
    """Detect and remove blank pages, writing the remaining pages to a new PDF."""
    cfg = config if config is not None else BlankDetectionConfig()
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=allow_overwrite,
    )

    report = detect_blank_pages(input_pdf, cfg)
    blank_infos = [info for info in report if info.is_blank]
    keep_indices = [info.page_index for info in report if not info.is_blank]
    if not keep_indices:
        raise EmptyPdfError("All pages were detected as blank; cannot create an empty PDF.")

    source_pages = len(report)
    with (
        atomic_output_path(resolved_output) as tmp_path,
        open_pdf(input_pdf, password=cfg.password) as src_doc,
        pymupdf.open() as out_doc,
    ):
        for idx in keep_indices:
            out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
        out_doc.save(tmp_path, garbage=4, deflate=True)

    if len(blank_infos) == 0:
        status = OperationStatus.WARNING
        warnings = ("No blank pages were detected; output preserves all original pages.",)
    else:
        status = OperationStatus.SUCCESS
        warnings = ()

    removed_numbers = ",".join(str(info.page_number) for info in blank_infos)

    return OperationResult(
        operation="remove_blank_pages",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=status,
        warnings=warnings,
        metrics={
            "source_pages": source_pages,
            "blank_pages_removed": len(blank_infos),
            "remaining_pages": len(keep_indices),
            "removed_page_numbers": removed_numbers,
            "output_bytes": resolved_output.stat().st_size,
        },
    )
