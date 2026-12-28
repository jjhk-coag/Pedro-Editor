"""Extensible PDF <-> Image conversion engine with multi-page TIFF support."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageOps, ImageSequence

from pedro_editor.core.exceptions import InvalidInputError, UnsupportedFormatError
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_dir,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import OperationResult, OperationStatus

SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
)

_PAGE_SIZES_PT: dict[str, tuple[float, float]] = {
    "a4": (595.28, 841.89),
    "a3": (841.89, 1190.55),
    "letter": (612.0, 792.0),
}

_VALID_PAGE_SIZES: frozenset[str] = frozenset({"auto", *_PAGE_SIZES_PT.keys()})


class OutputImageFormat(StrEnum):
    """Supported raster output formats for PDF-to-image conversion."""

    PNG = "png"
    JPG = "jpg"
    TIFF = "tiff"
    WEBP = "webp"


def _normalize_ext(ext: str) -> str:
    cleaned = ext.strip().lower()
    if not cleaned or cleaned == ".":
        raise InvalidInputError(f"Invalid file extension: {ext!r}")
    return cleaned if cleaned.startswith(".") else f".{cleaned}"


class ConverterRegistry:
    """Registry mapping normalized ``(source_ext, target_ext)`` pairs to handlers."""

    def __init__(self) -> None:
        self._handlers: dict[tuple[str, str], Callable[..., Any]] = {}

    def register(self, source_ext: str, target_ext: str, handler: Callable[..., Any]) -> None:
        """Register or replace a converter handler for a normalized format pair."""
        key = (_normalize_ext(source_ext), _normalize_ext(target_ext))
        self._handlers[key] = handler

    def get(self, source_ext: str, target_ext: str) -> Callable[..., Any] | None:
        """Look up a registered handler for a normalized format pair."""
        key = (_normalize_ext(source_ext), _normalize_ext(target_ext))
        return self._handlers.get(key)

    def supported_pairs(self) -> list[tuple[str, str]]:
        """Return all registered format pairs sorted lexicographically."""
        return sorted(self._handlers.keys())


@dataclass(frozen=True)
class PdfToImagesConfig:
    """Configuration for rendering PDF pages to raster image files."""

    output_format: OutputImageFormat = OutputImageFormat.PNG
    dpi: int = 150
    pages: str | None = None
    jpeg_quality: int = 90
    prefix: str | None = None
    allow_overwrite: bool = False
    password: str | None = None

    def __post_init__(self) -> None:
        if not (36 <= self.dpi <= 600):
            raise InvalidInputError(f"DPI must be between 36 and 600, got {self.dpi}")
        if not (1 <= self.jpeg_quality <= 100):
            raise InvalidInputError(
                f"jpeg_quality must be between 1 and 100, got {self.jpeg_quality}"
            )


@dataclass(frozen=True)
class ImagesToPdfConfig:
    """Configuration for assembling raster images (including multi-page TIFFs) into a PDF."""

    page_size: str = "auto"
    dpi: int = 150
    allow_overwrite: bool = False

    def __post_init__(self) -> None:
        if self.page_size.strip().lower() not in _VALID_PAGE_SIZES:
            raise InvalidInputError(
                f"Unsupported page_size {self.page_size!r}. "
                "Expected one of: auto, A4, A3, Letter."
            )
        if not (36 <= self.dpi <= 600):
            raise InvalidInputError(f"DPI must be between 36 and 600, got {self.dpi}")


def _save_pillow_image(img: Image.Image, target: Path, config: PdfToImagesConfig) -> None:
    fmt = config.output_format
    if fmt is OutputImageFormat.PNG:
        img.save(target, format="PNG")
    elif fmt is OutputImageFormat.JPG:
        img.save(target, format="JPEG", quality=config.jpeg_quality, optimize=True)
    elif fmt is OutputImageFormat.TIFF:
        img.save(target, format="TIFF")
    elif fmt is OutputImageFormat.WEBP:
        img.save(target, format="WEBP", quality=config.jpeg_quality)
    else:  # pragma: no cover - defensive guard for future enum additions
        raise UnsupportedFormatError(f"Unsupported output image format: {fmt!r}")


def pdf_to_images(
    input_pdf: Path,
    output_dir: Path,
    config: PdfToImagesConfig | None = None,
) -> OperationResult:
    """Render selected pages of ``input_pdf`` into raster image files in ``output_dir``."""
    cfg = config if config is not None else PdfToImagesConfig()
    prefix = cfg.prefix if cfg.prefix is not None else input_pdf.stem
    ext = cfg.output_format.value

    output_paths: list[Path] = []
    total_bytes = 0

    with open_pdf(input_pdf, password=cfg.password) as doc:
        page_indices = parse_page_range(cfg.pages, doc.page_count)
        resolved_dir = ensure_safe_output_dir(output_dir)

        targets: list[tuple[int, Path]] = []
        for page_idx in page_indices:
            page_num = page_idx + 1
            raw_target = resolved_dir / f"{prefix}_page_{page_num:04d}.{ext}"
            safe_target = ensure_safe_output_path(
                raw_target, [input_pdf], allow_overwrite=cfg.allow_overwrite
            )
            targets.append((page_idx, safe_target))

        for page_idx, safe_target in targets:
            pix = doc[page_idx].get_pixmap(dpi=cfg.dpi, alpha=False)
            with (
                atomic_output_path(safe_target) as tmp_path,
                Image.frombytes("RGB", [pix.width, pix.height], pix.samples) as img,
            ):
                _save_pillow_image(img, tmp_path, cfg)
            output_paths.append(safe_target)
            total_bytes += safe_target.stat().st_size

    return OperationResult(
        operation="pdf_to_images",
        input_paths=(input_pdf.resolve(),),
        output_paths=tuple(output_paths),
        status=OperationStatus.SUCCESS,
        metrics={
            "pages_exported": len(output_paths),
            "dpi": cfg.dpi,
            "format": cfg.output_format.value,
            "total_output_bytes": total_bytes,
        },
    )


def _normalize_frame_to_rgb(frame: Image.Image) -> Image.Image:
    """Apply EXIF orientation and flatten any alpha/transparency onto a white RGB canvas."""
    transposed = ImageOps.exif_transpose(frame)
    has_palette_transparency = transposed.mode == "P" and "transparency" in transposed.info

    if transposed.mode in ("RGBA", "LA", "PA") or has_palette_transparency:
        rgba = transposed.convert("RGBA")
        try:
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
        finally:
            rgba.close()
            if transposed is not frame:
                transposed.close()

    if transposed.mode == "RGB":
        return transposed.copy() if transposed is frame else transposed

    try:
        return transposed.convert("RGB")
    finally:
        if transposed is not frame:
            transposed.close()


def _compute_page_and_rect(
    img_width: int,
    img_height: int,
    page_size_key: str,
    dpi: int,
) -> tuple[float, float, pymupdf.Rect]:
    if page_size_key == "auto":
        page_w = img_width * 72.0 / dpi
        page_h = img_height * 72.0 / dpi
        return page_w, page_h, pymupdf.Rect(0, 0, page_w, page_h)

    page_w, page_h = _PAGE_SIZES_PT[page_size_key]
    scale = min(page_w / img_width, page_h / img_height)
    draw_w = img_width * scale
    draw_h = img_height * scale
    x0 = (page_w - draw_w) / 2.0
    y0 = (page_h - draw_h) / 2.0
    return page_w, page_h, pymupdf.Rect(x0, y0, x0 + draw_w, y0 + draw_h)


def images_to_pdf(
    input_images: Sequence[Path],
    output_pdf: Path,
    config: ImagesToPdfConfig | None = None,
) -> OperationResult:
    """Assemble one or more raster images (expanding multi-page TIFFs) into a single PDF."""
    cfg = config if config is not None else ImagesToPdfConfig()
    if not input_images:
        raise InvalidInputError("input_images cannot be empty.")

    for img_path in input_images:
        if not img_path.is_file():
            raise InvalidInputError(f"Image file not found: {img_path}")
        if img_path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
            raise UnsupportedFormatError(
                f"Unsupported image extension {img_path.suffix!r} for file: {img_path}"
            )

    resolved_out = ensure_safe_output_path(
        output_pdf, input_images, allow_overwrite=cfg.allow_overwrite
    )
    page_size_key = cfg.page_size.strip().lower()
    page_count = 0

    with atomic_output_path(resolved_out) as tmp_path, pymupdf.open() as doc:
        for img_path in input_images:
            with Image.open(img_path) as img:
                for frame in ImageSequence.Iterator(img):
                    with _normalize_frame_to_rgb(frame) as rgb:
                        page_w, page_h, target_rect = _compute_page_and_rect(
                            rgb.width, rgb.height, page_size_key, cfg.dpi
                        )
                        buf = BytesIO()
                        rgb.save(buf, format="PNG")
                        page = doc.new_page(width=page_w, height=page_h)
                        page.insert_image(target_rect, stream=buf.getvalue())
                        page_count += 1
        doc.save(tmp_path)

    return OperationResult(
        operation="images_to_pdf",
        input_paths=tuple(p.resolve() for p in input_images),
        output_paths=(resolved_out,),
        status=OperationStatus.SUCCESS,
        metrics={
            "input_files": len(input_images),
            "pages_created": page_count,
            "output_bytes": resolved_out.stat().st_size,
        },
    )


def create_default_registry() -> ConverterRegistry:
    """Create a ``ConverterRegistry`` pre-populated with built-in PDF <-> Image handlers."""
    registry = ConverterRegistry()
    for target_ext in (".png", ".jpg", ".jpeg", ".tiff", ".tif", ".webp"):
        registry.register(".pdf", target_ext, pdf_to_images)
    for source_ext in SUPPORTED_IMAGE_EXTENSIONS:
        registry.register(source_ext, ".pdf", images_to_pdf)
    return registry
