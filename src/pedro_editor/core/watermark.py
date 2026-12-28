"""PDF watermarking (text/image, single or tiled) and header/footer page numbering."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from pedro_editor.core.exceptions import InvalidInputError
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus


class PageNumberPosition(StrEnum):
    """Placement anchor for stamped page numbers."""

    BOTTOM_CENTER = "bottom_center"
    BOTTOM_RIGHT = "bottom_right"
    BOTTOM_LEFT = "bottom_left"
    TOP_CENTER = "top_center"
    TOP_RIGHT = "top_right"
    TOP_LEFT = "top_left"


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


def _load_unicode_font(size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a TrueType font supporting Polish/Unicode glyphs, with safe fallbacks."""
    candidates = [
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/calibri.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size_px)
            except OSError:
                continue
    return ImageFont.load_default()


@dataclass(frozen=True)
class WatermarkConfig:
    """Configuration for text or image PDF watermarks."""

    text: str | None = None
    image_path: Path | None = None
    opacity: float = 0.25
    rotation: float = 45.0
    font_size: float = 48.0
    color: tuple[float, float, float] = (0.5, 0.5, 0.5)
    tiled: bool = False
    pages: str | None = None
    allow_overwrite: bool = False
    password: str | None = None

    def __post_init__(self) -> None:
        has_text = bool(self.text and self.text.strip())
        has_image = self.image_path is not None
        if has_text == has_image:
            raise InvalidInputError("Specify exactly one of watermark 'text' or 'image_path'.")
        opacity = _validate_finite(self.opacity, "opacity")
        if not (0.05 <= opacity <= 1.0):
            raise InvalidInputError(f"opacity must be in [0.05, 1.0], got {opacity!r}")
        rotation = _validate_finite(self.rotation, "rotation")
        if not (-180.0 <= rotation <= 180.0):
            raise InvalidInputError(f"rotation must be in [-180, 180], got {rotation!r}")
        font_size = _validate_finite(self.font_size, "font_size")
        if font_size <= 0.0:
            raise InvalidInputError(f"font_size must be > 0, got {font_size!r}")
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "rotation", rotation)
        object.__setattr__(self, "font_size", font_size)
        object.__setattr__(self, "color", _validate_color(self.color, "color"))
        if self.image_path is not None:
            object.__setattr__(self, "image_path", Path(self.image_path))


@dataclass(frozen=True)
class PageNumberConfig:
    """Configuration for stamping page numbers onto PDF pages."""

    template: str = "Page {n} / {total}"
    position: PageNumberPosition = PageNumberPosition.BOTTOM_CENTER
    start_number: int = 1
    font_size: float = 10.0
    margin_pt: float = 24.0
    color: tuple[float, float, float] = (0.15, 0.15, 0.15)
    pages: str | None = None
    allow_overwrite: bool = False
    password: str | None = None

    def __post_init__(self) -> None:
        if not self.template or not self.template.strip():
            raise InvalidInputError("Page number template cannot be empty.")
        if isinstance(self.start_number, bool) or self.start_number < 0:
            raise InvalidInputError(f"start_number must be >= 0, got {self.start_number!r}")
        font_size = _validate_finite(self.font_size, "font_size")
        if font_size <= 0.0:
            raise InvalidInputError(f"font_size must be > 0, got {font_size!r}")
        margin_pt = _validate_finite(self.margin_pt, "margin_pt")
        if margin_pt < 0.0:
            raise InvalidInputError(f"margin_pt must be >= 0, got {margin_pt!r}")
        object.__setattr__(self, "font_size", font_size)
        object.__setattr__(self, "margin_pt", margin_pt)
        object.__setattr__(self, "color", _validate_color(self.color, "color"))


def _render_watermark_png(config: WatermarkConfig) -> tuple[bytes, float, float]:
    """Render a rotated, alpha-blended watermark PNG and return ``(png_bytes, pt_w, pt_h)``."""
    scale = 2.0  # crisp 144 DPI equivalent
    if config.image_path is not None:
        if not config.image_path.is_file():
            raise InvalidInputError(f"Watermark image not found: {config.image_path}")
        with Image.open(config.image_path) as raw:
            base = raw.convert("RGBA")
        if config.opacity < 1.0:
            r, g, b, a = base.split()
            a = a.point(lambda p: round(p * config.opacity))
            base = Image.merge("RGBA", (r, g, b, a))
        if abs(config.rotation) > 1e-3:
            base = base.rotate(config.rotation, expand=True, resample=Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        base.save(buf, format="PNG")
        return buf.getvalue(), base.width / scale, base.height / scale

    text = (config.text or "").strip()
    px_size = max(12, round(config.font_size * scale))
    font = _load_unicode_font(px_size)
    probe = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    probe_draw = ImageDraw.Draw(probe)
    bbox = probe_draw.textbbox((0, 0), text, font=font)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])
    pad = max(12, round(px_size * 0.3))
    canvas = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    rgb = tuple(round(c * 255) for c in config.color)
    alpha = max(1, min(255, round(config.opacity * 255)))
    draw.text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=(rgb[0], rgb[1], rgb[2], alpha))
    if abs(config.rotation) > 1e-3:
        canvas = canvas.rotate(config.rotation, expand=True, resample=Image.Resampling.BICUBIC)
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue(), canvas.width / scale, canvas.height / scale


def apply_watermark(
    input_path: Path,
    output_path: Path,
    config: WatermarkConfig,
) -> OperationResult:
    """Apply a text or image watermark to selected pages of a non-destructive copy."""
    src = Path(input_path)
    dst = ensure_safe_output_path(Path(output_path), [src], allow_overwrite=config.allow_overwrite)
    png_bytes, wm_w, wm_h = _render_watermark_png(config)

    with open_pdf(src, password=config.password) as doc:
        page_count = doc.page_count
        selected = (
            parse_page_range(config.pages, page_count)
            if config.pages
            else list(range(page_count))
        )
        for idx in selected:
            page = doc[idx]
            rect = page.rect
            if not config.tiled:
                cx = rect.x0 + rect.width * 0.5
                cy = rect.y0 + rect.height * 0.5
                target = pymupdf.Rect(
                    cx - wm_w * 0.5, cy - wm_h * 0.5, cx + wm_w * 0.5, cy + wm_h * 0.5
                )
                page.insert_image(target, stream=png_bytes, overlay=True)
            else:
                step_x = max(wm_w * 1.35, 140.0)
                step_y = max(wm_h * 1.35, 120.0)
                y = rect.y0 + wm_h * 0.25
                while y < rect.y1:
                    x = rect.x0 + wm_w * 0.25
                    while x < rect.x1:
                        target = pymupdf.Rect(x, y, x + wm_w, y + wm_h)
                        page.insert_image(target, stream=png_bytes, overlay=True)
                        x += step_x
                    y += step_y

        with atomic_output_path(dst) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "pages_watermarked": len(selected),
        "tiled": config.tiled,
    }
    return OperationResult(
        operation="apply_watermark",
        input_paths=(src.resolve(),),
        output_paths=(dst,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )


def _render_label_png(
    label: str,
    font_size_pt: float,
    color: tuple[float, float, float],
) -> tuple[bytes, float, float]:
    scale = 2.5
    font = _load_unicode_font(max(10, round(font_size_pt * scale)))
    probe = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    bbox = ImageDraw.Draw(probe).textbbox((0, 0), label, font=font)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])
    pad = 4
    img = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
    rgb = tuple(round(c * 255) for c in color)
    ImageDraw.Draw(img).text(
        (pad - bbox[0], pad - bbox[1]), label, font=font, fill=(rgb[0], rgb[1], rgb[2], 255)
    )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), img.width / scale, img.height / scale


def apply_page_numbers(
    input_path: Path,
    output_path: Path,
    config: PageNumberConfig,
) -> OperationResult:
    """Stamp formatted page numbers onto selected pages of a non-destructive copy."""
    src = Path(input_path)
    dst = ensure_safe_output_path(Path(output_path), [src], allow_overwrite=config.allow_overwrite)

    with open_pdf(src, password=config.password) as doc:
        page_count = doc.page_count
        selected = (
            parse_page_range(config.pages, page_count)
            if config.pages
            else list(range(page_count))
        )
        total = len(selected)
        for seq_idx, page_idx in enumerate(selected):
            page = doc[page_idx]
            rect = page.rect
            display_num = config.start_number + seq_idx
            try:
                label = config.template.format(n=display_num, total=total, page=page_idx + 1)
            except (KeyError, ValueError) as exc:
                raise InvalidInputError(f"Invalid page number template: {exc}") from exc

            if label.isascii():
                tw = pymupdf.get_text_length(label, fontname="helv", fontsize=config.font_size)
                th = config.font_size * 1.2
                x, y = _compute_number_origin(rect, tw, th, config.position, config.margin_pt)
                page.insert_text(
                    pymupdf.Point(x, y + config.font_size),
                    label,
                    fontname="helv",
                    fontsize=config.font_size,
                    color=config.color,
                    overlay=True,
                )
            else:
                png_bytes, lw, lh = _render_label_png(label, config.font_size, config.color)
                x, y = _compute_number_origin(rect, lw, lh, config.position, config.margin_pt)
                page.insert_image(
                    pymupdf.Rect(x, y, x + lw, y + lh), stream=png_bytes, overlay=True
                )

        with atomic_output_path(dst) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "pages_numbered": len(selected),
        "position": config.position.value,
    }
    return OperationResult(
        operation="apply_page_numbers",
        input_paths=(src.resolve(),),
        output_paths=(dst,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )


def _compute_number_origin(
    rect: pymupdf.Rect,
    text_w: float,
    text_h: float,
    position: PageNumberPosition,
    margin: float,
) -> tuple[float, float]:
    if position in (PageNumberPosition.TOP_LEFT, PageNumberPosition.BOTTOM_LEFT):
        x = rect.x0 + margin
    elif position in (PageNumberPosition.TOP_RIGHT, PageNumberPosition.BOTTOM_RIGHT):
        x = rect.x1 - margin - text_w
    else:
        x = rect.x0 + (rect.width - text_w) * 0.5

    if position in (
        PageNumberPosition.TOP_LEFT,
        PageNumberPosition.TOP_CENTER,
        PageNumberPosition.TOP_RIGHT,
    ):
        y = rect.y0 + margin
    else:
        y = rect.y1 - margin - text_h
    return (x, y)
