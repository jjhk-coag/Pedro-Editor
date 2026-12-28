"""DPI-aware PDF compression preserving transparency masks and annotations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, UnidentifiedImageError

from pedro_editor.core.exceptions import InvalidInputError
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_path,
    open_pdf,
)
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus

_PDF_POINTS_PER_INCH = 72.0
_MIN_DPI = 36
_MAX_DPI = 600
_MIN_JPEG_QUALITY = 10
_MAX_JPEG_QUALITY = 95


class CompressionPreset(StrEnum):
    """Named compression profiles with tuned DPI, JPEG quality, and color defaults."""

    LIGHT = "light"
    BALANCED = "balanced"
    STRONG = "strong"
    SCAN_GRAYSCALE = "scan_grayscale"


_PRESET_DEFAULTS: dict[CompressionPreset, tuple[int, int, bool]] = {
    CompressionPreset.LIGHT: (200, 85, False),
    CompressionPreset.BALANCED: (150, 72, False),
    CompressionPreset.STRONG: (110, 55, False),
    CompressionPreset.SCAN_GRAYSCALE: (150, 65, True),
}


@dataclass
class CompressionConfig:
    """Configuration for DPI-aware PDF compression."""

    preset: CompressionPreset = CompressionPreset.BALANCED
    target_dpi: int | None = None
    jpeg_quality: int | None = None
    grayscale: bool | None = None
    strip_metadata: bool = False
    allow_overwrite: bool = False
    password: str | None = None

    def resolved(self) -> tuple[int, int, bool]:
        """Return ``(effective_dpi, effective_quality, effective_grayscale)``."""
        default_dpi, default_quality, default_grayscale = _PRESET_DEFAULTS[self.preset]
        dpi = self.target_dpi if self.target_dpi is not None else default_dpi
        quality = self.jpeg_quality if self.jpeg_quality is not None else default_quality
        gray = self.grayscale if self.grayscale is not None else default_grayscale
        return dpi, quality, gray

    def __post_init__(self) -> None:
        dpi, quality, _ = self.resolved()
        if not (_MIN_DPI <= dpi <= _MAX_DPI):
            raise InvalidInputError(
                f"target_dpi must be between {_MIN_DPI} and {_MAX_DPI}, got {dpi}."
            )
        if not (_MIN_JPEG_QUALITY <= quality <= _MAX_JPEG_QUALITY):
            raise InvalidInputError(
                f"jpeg_quality must be between {_MIN_JPEG_QUALITY} and "
                f"{_MAX_JPEG_QUALITY}, got {quality}."
            )


def _has_transparency_smask(doc: pymupdf.Document, smask_xref: int) -> bool:
    """Return True if ``smask_xref`` contains non-opaque pixels or cannot be inspected."""
    if smask_xref == 0:
        return False
    try:
        smask_extracted = doc.extract_image(smask_xref)
    except (pymupdf.FileDataError, RuntimeError, ValueError, KeyError, OSError):
        return True

    smask_bytes = smask_extracted.get("image") if smask_extracted else None
    if not smask_bytes:
        return True

    try:
        with Image.open(BytesIO(smask_bytes)) as mask_img:
            extrema = mask_img.getextrema()
    except (UnidentifiedImageError, OSError, ValueError):
        return True

    if isinstance(extrema, tuple) and len(extrema) == 2 and isinstance(extrema[0], int):
        return extrema[0] < 255
    return True


def _stream_byte_size(doc: pymupdf.Document, xref: int, fallback: int) -> int:
    """Return the actual compressed/stored byte length of an image stream in the PDF."""
    try:
        raw_stream = doc.xref_stream_raw(xref)
        if raw_stream:
            return len(raw_stream)
    except (pymupdf.FileDataError, RuntimeError, ValueError):
        pass
    return fallback


def _max_display_size_inches(page: pymupdf.Page, xref: int) -> tuple[float, float]:
    """Compute the largest rendered width and height (in inches) of ``xref`` on ``page``."""
    rects = page.get_image_rects(xref)
    valid_widths = [rect.width for rect in rects if rect.width > 0]
    valid_heights = [rect.height for rect in rects if rect.height > 0]

    width_pt = max(valid_widths) if valid_widths else page.rect.width
    height_pt = max(valid_heights) if valid_heights else page.rect.height

    return max(width_pt / _PDF_POINTS_PER_INCH, 1e-3), max(height_pt / _PDF_POINTS_PER_INCH, 1e-3)


def _convert_image_mode(img: Image.Image, *, grayscale: bool) -> Image.Image:
    """Convert a Pillow image to JPEG-compatible ``L`` or ``RGB`` mode safely."""
    if grayscale:
        if img.mode == "L":
            return img.copy()
        return img.convert("L")

    if img.mode == "RGB":
        return img.copy()

    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        with (
            img.convert("RGBA") as rgba,
            Image.new("RGB", rgba.size, (255, 255, 255)) as background,
        ):
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background.copy()

    return img.convert("RGB")


def _recompress_image_bytes(
    orig_bytes: bytes,
    orig_w: int,
    orig_h: int,
    target_w: int,
    target_h: int,
    *,
    jpeg_quality: int,
    grayscale: bool,
) -> bytes | None:
    """Optionally downsample and encode image bytes to optimized JPEG."""
    try:
        with Image.open(BytesIO(orig_bytes)) as img:
            converted = _convert_image_mode(img, grayscale=grayscale)
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    try:
        if orig_w > target_w or orig_h > target_h:
            converted.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)

        buf = BytesIO()
        converted.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        return buf.getvalue()
    finally:
        converted.close()


def compress_pdf(
    input_pdf: Path,
    output_pdf: Path,
    config: CompressionConfig | None = None,
) -> OperationResult:
    """Compress a PDF by selectively downsampling and recompressing embedded raster images.

    Preserves transparency masks (``smask != 0``), PDF annotations, comments, and forms.
    """
    cfg = config if config is not None else CompressionConfig()
    target_dpi, jpeg_quality, grayscale = cfg.resolved()

    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=cfg.allow_overwrite,
    )

    images_inspected = 0
    images_recompressed = 0
    processed_xrefs: set[int] = set()

    with (
        atomic_output_path(resolved_output) as tmp_path,
        open_pdf(input_pdf, password=cfg.password) as doc,
    ):
        size_before = input_pdf.stat().st_size

        for page in doc:
            for img_info in page.get_images(full=True):
                xref = int(img_info[0])
                smask = int(img_info[1])

                if xref in processed_xrefs:
                    continue
                processed_xrefs.add(xref)
                images_inspected += 1

                # Preserve images that carry a real transparency/soft mask.
                # PyMuPDF can attach a fully opaque dummy SMask when embedding raw BMPs.
                if smask != 0 and _has_transparency_smask(doc, smask):
                    continue

                try:
                    extracted = doc.extract_image(xref)
                except (pymupdf.FileDataError, RuntimeError, ValueError, KeyError, OSError):
                    continue

                if not extracted:
                    continue

                orig_bytes = extracted.get("image")
                orig_w = int(extracted.get("width", 0))
                orig_h = int(extracted.get("height", 0))
                if not orig_bytes or orig_w <= 0 or orig_h <= 0:
                    continue

                baseline_size = _stream_byte_size(doc, xref, len(orig_bytes))
                max_w_in, max_h_in = _max_display_size_inches(page, xref)
                target_w = max(1, int(round(max_w_in * target_dpi)))
                target_h = max(1, int(round(max_h_in * target_dpi)))

                new_bytes = _recompress_image_bytes(
                    orig_bytes,
                    orig_w,
                    orig_h,
                    target_w,
                    target_h,
                    jpeg_quality=jpeg_quality,
                    grayscale=grayscale,
                )
                if not new_bytes:
                    continue

                if len(new_bytes) < baseline_size or grayscale:
                    page.replace_image(xref, stream=new_bytes)
                    images_recompressed += 1

        if cfg.strip_metadata:
            doc.set_metadata({})
            doc.del_xml_metadata()

        doc.save(
            tmp_path,
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            clean=True,
        )

    size_after = resolved_output.stat().st_size
    saved_bytes = size_before - size_after
    reduction_percent = round((saved_bytes / size_before) * 100, 2) if size_before > 0 else 0.0

    warnings: list[str] = []
    status = OperationStatus.SUCCESS
    if size_after >= size_before:
        status = OperationStatus.WARNING
        warnings.append(
            f"Compressed output ({size_after} bytes) is not smaller than input "
            f"({size_before} bytes)."
        )

    metrics: dict[str, MetricValue] = {
        "size_before_bytes": size_before,
        "size_after_bytes": size_after,
        "saved_bytes": saved_bytes,
        "reduction_percent": reduction_percent,
        "images_inspected": images_inspected,
        "images_recompressed": images_recompressed,
        "preset": cfg.preset.value,
        "target_dpi": target_dpi,
        "jpeg_quality": jpeg_quality,
        "grayscale": grayscale,
    }

    return OperationResult(
        operation="compress_pdf",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=status,
        warnings=tuple(warnings),
        metrics=metrics,
    )
