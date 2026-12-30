"""DPI-aware PDF compression preserving transparency masks and annotations."""

from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import dataclass, replace
from enum import StrEnum
from io import BytesIO
from pathlib import Path
from uuid import uuid4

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
_MIN_QUALITY_PERCENT = 1
_MAX_QUALITY_PERCENT = 100
_MIN_TARGET_MAX_BYTES = 1024

_QUALITY_ANCHORS: tuple[tuple[int, int, int], ...] = (
    (1, 50, 15),
    (25, 96, 42),
    (50, 135, 62),
    (75, 180, 78),
    (100, 300, 95),
)

_ESTIMATE_CACHE_MAX = 8
_ESTIMATE_IMAGE_SAMPLE_LIMIT = 12


@dataclass(frozen=True)
class _CachedImageSample:
    orig_bytes: bytes
    orig_w: int
    orig_h: int
    max_w_in: float
    max_h_in: float
    baseline_size: int


@dataclass(frozen=True)
class _CachedPdfInspection:
    file_size: int
    image_count: int
    total_image_baseline: int
    samples: tuple[_CachedImageSample, ...]


_INSPECTION_CACHE: OrderedDict[tuple[str, int, int], _CachedPdfInspection] = OrderedDict()


def quality_percent_to_params(quality_percent: int) -> tuple[int, int]:
    """Map a user-friendly ``1..100`` quality percent to ``(target_dpi, jpeg_quality)``."""
    if isinstance(quality_percent, bool) or not isinstance(quality_percent, int):
        raise InvalidInputError(
            f"quality_percent must be an integer between {_MIN_QUALITY_PERCENT} and "
            f"{_MAX_QUALITY_PERCENT}, got {quality_percent!r}."
        )
    if not (_MIN_QUALITY_PERCENT <= quality_percent <= _MAX_QUALITY_PERCENT):
        raise InvalidInputError(
            f"quality_percent must be between {_MIN_QUALITY_PERCENT} and "
            f"{_MAX_QUALITY_PERCENT}, got {quality_percent}."
        )

    for idx in range(len(_QUALITY_ANCHORS) - 1):
        p0, d0, q0 = _QUALITY_ANCHORS[idx]
        p1, d1, q1 = _QUALITY_ANCHORS[idx + 1]
        if p0 <= quality_percent <= p1:
            t = (quality_percent - p0) / (p1 - p0)
            dpi = int(round(d0 + t * (d1 - d0)))
            jq = int(round(q0 + t * (q1 - q0)))
            return (
                max(_MIN_DPI, min(_MAX_DPI, dpi)),
                max(_MIN_JPEG_QUALITY, min(_MAX_JPEG_QUALITY, jq)),
            )

    return _QUALITY_ANCHORS[-1][1], _QUALITY_ANCHORS[-1][2]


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


@dataclass(frozen=True)
class CompressionEstimate:
    """Fast pre-compression size estimate without writing any output files."""

    original_bytes: int
    estimated_bytes: int
    estimated_reduction_percent: float
    effective_dpi: int
    effective_jpeg_quality: int
    image_count: int
    text_only_pdf: bool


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
    quality_percent: int | None = None
    target_max_bytes: int | None = None

    def resolved(self) -> tuple[int, int, bool]:
        """Return ``(effective_dpi, effective_quality, effective_grayscale)``."""
        default_dpi, default_quality, default_grayscale = _PRESET_DEFAULTS[self.preset]
        if self.quality_percent is not None:
            default_dpi, default_quality = quality_percent_to_params(self.quality_percent)
        dpi = self.target_dpi if self.target_dpi is not None else default_dpi
        quality = self.jpeg_quality if self.jpeg_quality is not None else default_quality
        gray = self.grayscale if self.grayscale is not None else default_grayscale
        return dpi, quality, gray

    def __post_init__(self) -> None:
        if self.quality_percent is not None:
            quality_percent_to_params(self.quality_percent)
        if self.target_max_bytes is not None:
            if isinstance(self.target_max_bytes, bool) or not isinstance(
                self.target_max_bytes, int
            ):
                raise InvalidInputError(
                    f"target_max_bytes must be an integer >= {_MIN_TARGET_MAX_BYTES}, "
                    f"got {self.target_max_bytes!r}."
                )
            if self.target_max_bytes < _MIN_TARGET_MAX_BYTES:
                raise InvalidInputError(
                    f"target_max_bytes must be >= {_MIN_TARGET_MAX_BYTES}, "
                    f"got {self.target_max_bytes}."
                )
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


def _inspect_pdf_for_estimate(input_pdf: Path, password: str | None) -> _CachedPdfInspection:
    resolved = input_pdf.resolve()
    stat = resolved.stat()
    cache_key = (str(resolved), stat.st_mtime_ns, stat.st_size)
    cached = _INSPECTION_CACHE.get(cache_key)
    if cached is not None:
        _INSPECTION_CACHE.move_to_end(cache_key)
        return cached

    samples: list[_CachedImageSample] = []
    processed_xrefs: set[int] = set()
    image_count = 0
    total_baseline = 0

    with open_pdf(resolved, password=password) as doc:
        for page in doc:
            for img_info in page.get_images(full=True):
                xref = int(img_info[0])
                smask = int(img_info[1])
                if xref in processed_xrefs:
                    continue
                processed_xrefs.add(xref)
                image_count += 1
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
                total_baseline += baseline_size
                samples.append(
                    _CachedImageSample(
                        orig_bytes=orig_bytes,
                        orig_w=orig_w,
                        orig_h=orig_h,
                        max_w_in=max_w_in,
                        max_h_in=max_h_in,
                        baseline_size=baseline_size,
                    )
                )

    samples.sort(key=lambda s: s.baseline_size, reverse=True)
    inspection = _CachedPdfInspection(
        file_size=stat.st_size,
        image_count=image_count,
        total_image_baseline=total_baseline,
        samples=tuple(samples[:_ESTIMATE_IMAGE_SAMPLE_LIMIT]),
    )
    _INSPECTION_CACHE[cache_key] = inspection
    while len(_INSPECTION_CACHE) > _ESTIMATE_CACHE_MAX:
        _INSPECTION_CACHE.popitem(last=False)
    return inspection


def estimate_compressed_size(
    input_pdf: Path,
    config: CompressionConfig | None = None,
) -> CompressionEstimate:
    """Estimate output file size for ``config`` without writing any PDF to disk."""
    cfg = config if config is not None else CompressionConfig()
    target_dpi, jpeg_quality, grayscale = cfg.resolved()
    inspection = _inspect_pdf_for_estimate(input_pdf, cfg.password)
    original_bytes = inspection.file_size
    if original_bytes <= 0:
        return CompressionEstimate(
            original_bytes=0,
            estimated_bytes=0,
            estimated_reduction_percent=0.0,
            effective_dpi=target_dpi,
            effective_jpeg_quality=jpeg_quality,
            image_count=0,
            text_only_pdf=True,
        )

    if not inspection.samples:
        factor = 0.92 if cfg.strip_metadata else 0.96
        est = max(512, int(round(original_bytes * factor)))
        red = round(((original_bytes - est) / original_bytes) * 100.0, 1)
        return CompressionEstimate(
            original_bytes=original_bytes,
            estimated_bytes=est,
            estimated_reduction_percent=max(0.0, red),
            effective_dpi=target_dpi,
            effective_jpeg_quality=jpeg_quality,
            image_count=inspection.image_count,
            text_only_pdf=True,
        )

    sampled_baseline = 0
    sampled_new = 0
    for sample in inspection.samples:
        sampled_baseline += sample.baseline_size
        target_w = max(1, int(round(sample.max_w_in * target_dpi)))
        target_h = max(1, int(round(sample.max_h_in * target_dpi)))
        new_bytes = _recompress_image_bytes(
            sample.orig_bytes,
            sample.orig_w,
            sample.orig_h,
            target_w,
            target_h,
            jpeg_quality=jpeg_quality,
            grayscale=grayscale,
        )
        if new_bytes and (len(new_bytes) < sample.baseline_size or grayscale):
            sampled_new += len(new_bytes)
        else:
            sampled_new += sample.baseline_size

    ratio = (sampled_new / sampled_baseline) if sampled_baseline > 0 else 1.0
    estimated_images = inspection.total_image_baseline * ratio
    non_image_overhead = max(0.0, original_bytes - inspection.total_image_baseline)
    overhead_factor = 0.90 if cfg.strip_metadata else 0.95
    estimated_bytes = max(512, int(round(estimated_images + non_image_overhead * overhead_factor)))
    red = round(((original_bytes - estimated_bytes) / original_bytes) * 100.0, 1)
    return CompressionEstimate(
        original_bytes=original_bytes,
        estimated_bytes=estimated_bytes,
        estimated_reduction_percent=red,
        effective_dpi=target_dpi,
        effective_jpeg_quality=jpeg_quality,
        image_count=inspection.image_count,
        text_only_pdf=False,
    )


def _compress_pdf_once(
    input_pdf: Path,
    resolved_output: Path,
    cfg: CompressionConfig,
) -> OperationResult:
    """Run a single DPI/quality compression pass to ``resolved_output``."""
    target_dpi, jpeg_quality, grayscale = cfg.resolved()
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
    if cfg.quality_percent is not None:
        metrics["quality_percent"] = cfg.quality_percent

    return OperationResult(
        operation="compress_pdf",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=status,
        warnings=tuple(warnings),
        metrics=metrics,
    )


def compress_pdf(
    input_pdf: Path,
    output_pdf: Path,
    config: CompressionConfig | None = None,
) -> OperationResult:
    """Compress a PDF by selectively downsampling and recompressing embedded raster images.

    Preserves transparency masks (``smask != 0``), PDF annotations, comments, and forms.
    When ``config.target_max_bytes`` is set, performs a bounded binary search over
    ``quality_percent`` (1..100) to find the highest quality fitting within the limit.
    """
    cfg = config if config is not None else CompressionConfig()
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=cfg.allow_overwrite,
    )

    if cfg.target_max_bytes is None:
        return _compress_pdf_once(input_pdf, resolved_output, cfg)

    target_limit = cfg.target_max_bytes
    temp_files: list[Path] = []
    resolved_output.parent.mkdir(parents=True, exist_ok=True)

    def _try_candidate(pass_cfg: CompressionConfig, tag: str) -> tuple[OperationResult, Path]:
        cand_path = resolved_output.parent / f".{resolved_output.stem}.{tag}.{uuid4().hex[:8]}.pdf"
        temp_files.append(cand_path)
        res = _compress_pdf_once(input_pdf, cand_path, pass_cfg)
        return res, cand_path

    try:
        best_meeting: tuple[int, OperationResult, Path] | None = None
        smallest: tuple[int, int, OperationResult, Path] | None = None

        low = _MIN_QUALITY_PERCENT
        high = _MAX_QUALITY_PERCENT
        for step in range(7):
            if low > high:
                break
            mid = (low + high) // 2
            cand_cfg = replace(
                cfg,
                target_dpi=None,
                jpeg_quality=None,
                quality_percent=mid,
                target_max_bytes=None,
                allow_overwrite=True,
            )
            res, cand_path = _try_candidate(cand_cfg, f"q{mid}_{step}")
            size_after = int(res.metrics["size_after_bytes"])
            if smallest is None or size_after < smallest[0]:
                smallest = (size_after, mid, res, cand_path)
            if size_after <= target_limit:
                if best_meeting is None or mid > best_meeting[0]:
                    best_meeting = (mid, res, cand_path)
                low = mid + 1
            else:
                high = mid - 1

        chosen_quality: int
        target_met: bool
        if best_meeting is not None:
            chosen_quality, chosen_res, chosen_path = best_meeting
            target_met = True
        else:
            min_cfg = replace(
                cfg,
                target_dpi=_MIN_DPI,
                jpeg_quality=_MIN_JPEG_QUALITY,
                quality_percent=None,
                target_max_bytes=None,
                allow_overwrite=True,
            )
            min_res, min_path = _try_candidate(min_cfg, "minfloor")
            min_size = int(min_res.metrics["size_after_bytes"])
            if min_size <= target_limit:
                chosen_quality, chosen_res, chosen_path = 1, min_res, min_path
                target_met = True
            elif smallest is not None and smallest[0] <= min_size:
                chosen_quality, chosen_res, chosen_path = smallest[1], smallest[2], smallest[3]
                target_met = False
            else:
                chosen_quality, chosen_res, chosen_path = 1, min_res, min_path
                target_met = False

        os.replace(chosen_path, resolved_output)
        temp_files = [p for p in temp_files if p != chosen_path]

        metrics = dict(chosen_res.metrics)
        metrics["target_max_bytes"] = target_limit
        metrics["target_met"] = target_met
        metrics["auto_quality_percent"] = chosen_quality

        warnings = list(chosen_res.warnings)
        status = chosen_res.status
        if not target_met:
            status = OperationStatus.WARNING
            warnings.append(
                f"Could not reach target max size ({target_limit} bytes); "
                f"smallest achieved size is {metrics['size_after_bytes']} bytes."
            )

        return OperationResult(
            operation="compress_pdf",
            input_paths=(input_pdf.resolve(),),
            output_paths=(resolved_output,),
            status=status,
            warnings=tuple(warnings),
            metrics=metrics,
        )
    finally:
        for tmp in temp_files:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
