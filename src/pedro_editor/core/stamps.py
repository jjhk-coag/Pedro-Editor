"""Core stamp rendering and PDF application engine (no Qt/UI imports)."""

from __future__ import annotations

import datetime
import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont, ImageOps

from pedro_editor.core.exceptions import (
    InvalidInputError,
    InvalidPageRangeError,
    UnsupportedFormatError,
)
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus

SUPPORTED_STAMP_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".svg"}
)

MIN_STAMP_OPACITY = 0.05
MAX_STAMP_OPACITY = 1.0
DEFAULT_STAMP_DPI = 240
MIN_STAMP_DPI = 36
MAX_STAMP_DPI = 600

_FONT_CANDIDATES_BOLD: tuple[str, ...] = (
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)
_FONT_CANDIDATES_REGULAR: tuple[str, ...] = (
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


class StampPreset(StrEnum):
    """Built-in construction and office stamp presets."""

    APPROVED = "approved"
    FOR_CONSTRUCTION = "for_construction"
    CERTIFIED_COPY = "certified_copy"
    FOR_REVIEW = "for_review"
    REJECTED = "rejected"
    AS_BUILT = "as_built"


class StampKind(StrEnum):
    """Category of stamp content."""

    PRESET = "preset"
    TEXT = "text"
    IMAGE = "image"


_PRESET_TEXTS: dict[StampPreset, tuple[str, str]] = {
    StampPreset.APPROVED: ("ZATWIERDZONO", "APPROVED"),
    StampPreset.FOR_CONSTRUCTION: ("DO REALIZACJI", "FOR CONSTRUCTION"),
    StampPreset.CERTIFIED_COPY: ("ZGODNE Z ORYGINAŁEM", "CERTIFIED COPY"),
    StampPreset.FOR_REVIEW: ("DO WERYFIKACJI", "FOR REVIEW"),
    StampPreset.REJECTED: ("ODRZUCONO", "REJECTED"),
    StampPreset.AS_BUILT: ("POWYKONAWCZE", "AS-BUILT"),
}

_PRESET_COLORS: dict[StampPreset, tuple[float, float, float]] = {
    StampPreset.APPROVED: (0.10, 0.52, 0.22),
    StampPreset.FOR_CONSTRUCTION: (0.09, 0.32, 0.65),
    StampPreset.CERTIFIED_COPY: (0.18, 0.24, 0.45),
    StampPreset.FOR_REVIEW: (0.80, 0.42, 0.05),
    StampPreset.REJECTED: (0.76, 0.12, 0.14),
    StampPreset.AS_BUILT: (0.42, 0.18, 0.58),
}


def get_preset_stamp_text(preset: StampPreset, lang: str = "pl") -> str:
    """Return the localized label for ``preset`` (``'pl'`` or ``'en'``)."""
    pl_text, en_text = _PRESET_TEXTS[preset]
    if lang.strip().lower().startswith("en"):
        return en_text
    return pl_text


def get_preset_stamp_color(preset: StampPreset) -> tuple[float, float, float]:
    """Return the normalized RGB color ``(r, g, b)`` for ``preset``."""
    return _PRESET_COLORS[preset]


def _validate_finite_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidInputError(f"{name} must be a finite number, got {value!r}")
    fval = float(value)
    if not math.isfinite(fval):
        raise InvalidInputError(f"{name} must be finite, got {value!r}")
    return fval


def _validate_color(color: object) -> tuple[float, float, float]:
    if not isinstance(color, (tuple, list)) or len(color) != 3:
        raise InvalidInputError(
            f"color must be an RGB tuple of 3 floats in [0.0, 1.0], got {color!r}"
        )
    channels: list[float] = []
    for idx, ch in enumerate(color):
        fval = _validate_finite_float(ch, f"color[{idx}]")
        if not (0.0 <= fval <= 1.0):
            raise InvalidInputError(
                f"color[{idx}] must be within [0.0, 1.0], got {fval}"
            )
        channels.append(fval)
    return (channels[0], channels[1], channels[2])


def _validate_dpi(dpi: object) -> int:
    if isinstance(dpi, bool) or not isinstance(dpi, int):
        raise InvalidInputError(
            f"dpi must be an integer between {MIN_STAMP_DPI} and {MAX_STAMP_DPI}, got {dpi!r}"
        )
    if not (MIN_STAMP_DPI <= dpi <= MAX_STAMP_DPI):
        raise InvalidInputError(
            f"dpi must be between {MIN_STAMP_DPI} and {MAX_STAMP_DPI}, got {dpi}"
        )
    return dpi


@dataclass(frozen=True)
class StampPlacement:
    """Geometry, rotation, and opacity describing where a stamp sits on a PDF page."""

    page_number: int
    x: float
    y: float
    width: float
    height: float
    rotation: float = 0.0
    opacity: float = 0.85

    def __post_init__(self) -> None:
        if isinstance(self.page_number, bool) or not isinstance(self.page_number, int):
            raise InvalidInputError(
                f"page_number must be an integer >= 1, got {self.page_number!r}"
            )
        if self.page_number < 1:
            raise InvalidInputError(
                f"page_number must be >= 1, got {self.page_number}"
            )

        _validate_finite_float(self.x, "x")
        _validate_finite_float(self.y, "y")

        width = _validate_finite_float(self.width, "width")
        if width <= 0.0:
            raise InvalidInputError(f"width must be > 0, got {width}")

        height = _validate_finite_float(self.height, "height")
        if height <= 0.0:
            raise InvalidInputError(f"height must be > 0, got {height}")

        _validate_finite_float(self.rotation, "rotation")

        opacity = _validate_finite_float(self.opacity, "opacity")
        if not (MIN_STAMP_OPACITY <= opacity <= MAX_STAMP_OPACITY):
            raise InvalidInputError(
                f"opacity must be between {MIN_STAMP_OPACITY} and {MAX_STAMP_OPACITY}, "
                f"got {opacity}"
            )


@dataclass(frozen=True)
class StampSpec:
    """Full specification for rendering and applying a single stamp."""

    kind: StampKind
    placement: StampPlacement
    preset: StampPreset | None = None
    lang: str = "pl"
    text: str | None = None
    subtitle: str | None = None
    include_date: bool = True
    date_str: str | None = None
    signer: str | None = None
    color: tuple[float, float, float] | None = None
    image_path: Path | None = None
    as_annotation: bool = True
    author: str = "Pedro-Editor"
    recolor: tuple[float, float, float] | None = None
    replace_from_color: tuple[float, float, float] | None = None
    replace_to_color: tuple[float, float, float] | None = None
    replace_tolerance: float = 0.25

    def __post_init__(self) -> None:
        if self.kind is StampKind.PRESET:
            if self.preset is None:
                raise InvalidInputError("preset must be provided when kind is StampKind.PRESET.")
        elif self.kind is StampKind.TEXT:
            if not self.text or not self.text.strip():
                raise InvalidInputError(
                    "Non-empty text must be provided when kind is StampKind.TEXT."
                )
        elif self.kind is StampKind.IMAGE:
            if self.image_path is None:
                raise InvalidInputError(
                    "image_path must be provided when kind is StampKind.IMAGE."
                )
        else:
            raise InvalidInputError(f"Unsupported stamp kind: {self.kind!r}")

        if self.color is not None:
            _validate_color(self.color)
        if self.recolor is not None:
            _validate_color(self.recolor)
        if self.replace_from_color is not None:
            _validate_color(self.replace_from_color)
        if self.replace_to_color is not None:
            _validate_color(self.replace_to_color)
        tol = _validate_finite_float(self.replace_tolerance, "replace_tolerance")
        if not (0.01 <= tol <= 1.0):
            raise InvalidInputError(
                f"replace_tolerance must be between 0.01 and 1.0, got {tol}"
            )


def _load_font(size: int, *, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=max(8, size))
            except OSError:
                continue
    return ImageFont.load_default()


def _rgb_float_to_uint8(color: tuple[float, float, float]) -> tuple[int, int, int]:
    return (
        max(0, min(255, round(color[0] * 255))),
        max(0, min(255, round(color[1] * 255))),
        max(0, min(255, round(color[2] * 255))),
    )


def _apply_recolor(img: Image.Image, target_rgb: tuple[float, float, float]) -> Image.Image:
    """Recolor a stamp image monotonically toward ``target_rgb`` while preserving alpha."""
    rgba = img.convert("RGBA")
    alpha = rgba.getchannel("A")
    gray = ImageOps.grayscale(rgba.convert("RGB"))
    tint_rgb = _rgb_float_to_uint8(target_rgb)
    colored = ImageOps.colorize(gray, black=tint_rgb, white=(255, 255, 255))
    colored.putalpha(alpha)
    return colored


def _apply_color_replace(
    img: Image.Image,
    src_rgb: tuple[float, float, float],
    dst_rgb: tuple[float, float, float],
    tolerance: float,
) -> Image.Image:
    """Replace pixels near ``src_rgb`` with ``dst_rgb`` preserving alpha (C-accelerated Pillow)."""
    from PIL import ImageChops

    rgba = img.convert("RGBA")
    rgb = rgba.convert("RGB")
    alpha = rgba.getchannel("A")
    sr, sg, sb = _rgb_float_to_uint8(src_rgb)
    dr, dg, db = _rgb_float_to_uint8(dst_rgb)
    thr = max(1.0, float(tolerance) * 255.0)

    ref = Image.new("RGB", rgb.size, (sr, sg, sb))
    diff = ImageChops.difference(rgb, ref)
    dr_ch, dg_ch, db_ch = diff.split()
    max_diff = ImageChops.lighter(ImageChops.lighter(dr_ch, dg_ch), db_ch)

    # Soft mask: 255 inside tolerance core, smooth linear falloff to 0 at thr
    core = thr * 0.65
    span = max(1.0, thr - core)
    lut = [
        255 if v <= core else (0 if v >= thr else round(255.0 * (1.0 - (v - core) / span)))
        for v in range(256)
    ]
    mask = max_diff.point(lut, mode="L")
    target = Image.new("RGB", rgb.size, (dr, dg, db))
    replaced = Image.composite(target, rgb, mask)
    replaced.putalpha(alpha)
    return replaced


def _apply_opacity(img: Image.Image, opacity: float) -> Image.Image:
    if opacity >= 1.0:
        return img
    rgba = img.convert("RGBA")
    r, g, b, a = rgba.split()
    scaled_a = a.point(lambda val: round(val * opacity))
    return Image.merge("RGBA", (r, g, b, scaled_a))


def _fit_font_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    *,
    bold: bool = True,
    initial_size: int = 120,
    min_size: int = 8,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = max(min_size, initial_size)
    while size >= min_size:
        font = _load_font(size, bold=bold)
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        if tw <= max_width and th <= max_height:
            return font
        step = max(1, size // 12)
        size -= step
    return _load_font(min_size, bold=bold)


def _resolve_text_stamp_content(
    spec: StampSpec,
) -> tuple[str, tuple[float, float, float], list[str]]:
    if spec.kind is StampKind.PRESET:
        assert spec.preset is not None
        title = get_preset_stamp_text(spec.preset, spec.lang)
        color = spec.color if spec.color is not None else get_preset_stamp_color(spec.preset)
    else:
        assert spec.text is not None
        title = spec.text.strip()
        color = spec.color if spec.color is not None else (0.10, 0.25, 0.55)

    meta_lines: list[str] = []
    if spec.subtitle and spec.subtitle.strip():
        meta_lines.append(spec.subtitle.strip())
    if spec.include_date:
        date_val = (
            spec.date_str.strip()
            if spec.date_str and spec.date_str.strip()
            else datetime.date.today().strftime("%Y-%m-%d")
        )
        meta_lines.append(date_val)
    if spec.signer and spec.signer.strip():
        meta_lines.append(spec.signer.strip())

    return title, color, meta_lines


def _render_text_stamp(spec: StampSpec, px_w: int, px_h: int) -> Image.Image:
    title, rgb_float, meta_lines = _resolve_text_stamp_content(spec)
    cr, cg, cb = _rgb_float_to_uint8(rgb_float)
    ink = (cr, cg, cb, 255)
    subtle_fill = (255, 255, 255, 215)

    img = Image.new("RGBA", (px_w, px_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    outer_stroke = max(2, round(min(px_w, px_h) * 0.032))
    inner_stroke = max(1, round(outer_stroke * 0.45))
    gap = max(2, round(outer_stroke * 1.4))
    outer_pad = max(1, outer_stroke // 2 + 1)
    radius_outer = max(4, round(min(px_w, px_h) * 0.08))
    radius_inner = max(2, radius_outer - gap)

    draw.rounded_rectangle(
        [outer_pad, outer_pad, px_w - outer_pad - 1, px_h - outer_pad - 1],
        radius=radius_outer,
        fill=subtle_fill,
        outline=ink,
        width=outer_stroke,
    )

    inner_inset = outer_pad + outer_stroke + gap
    if inner_inset * 2 < min(px_w, px_h) - 4:
        draw.rounded_rectangle(
            [inner_inset, inner_inset, px_w - inner_inset - 1, px_h - inner_inset - 1],
            radius=radius_inner,
            outline=ink,
            width=inner_stroke,
        )
        content_left = inner_inset + inner_stroke + gap
        content_top = inner_inset + inner_stroke + max(2, gap // 2)
        content_right = px_w - content_left
        content_bottom = px_h - content_top
    else:
        content_left = outer_pad + outer_stroke + 2
        content_top = outer_pad + outer_stroke + 2
        content_right = px_w - content_left
        content_bottom = px_h - content_top

    content_w = max(10, content_right - content_left)
    content_h = max(10, content_bottom - content_top)

    if meta_lines:
        title_box_h = max(8, round(content_h * 0.48))
        meta_area_h = max(8, content_h - title_box_h - max(2, round(content_h * 0.06)))
    else:
        title_box_h = content_h
        meta_area_h = 0

    title_font = _fit_font_size(
        draw,
        title,
        max_width=round(content_w * 0.94),
        max_height=round(title_box_h * 0.92),
        bold=True,
        initial_size=max(12, round(title_box_h * 0.85)),
    )
    t_bbox = draw.textbbox((0, 0), title, font=title_font)
    t_w = t_bbox[2] - t_bbox[0]
    t_h = t_bbox[3] - t_bbox[1]
    tx = content_left + (content_w - t_w) / 2.0 - t_bbox[0]
    ty = content_top + (title_box_h - t_h) / 2.0 - t_bbox[1]
    draw.text((tx, ty), title, font=title_font, fill=ink)

    if meta_lines:
        divider_y = content_top + title_box_h + max(1, round(content_h * 0.03))
        divider_w = max(1, round(inner_stroke * 0.9))
        draw.line(
            [(content_left + round(content_w * 0.04), divider_y),
             (content_right - round(content_w * 0.04), divider_y)],
            fill=ink,
            width=divider_w,
        )

        line_slot_h = meta_area_h / len(meta_lines)
        meta_start_y = content_bottom - meta_area_h
        # Find a consistent readable font size that fits all meta lines.
        min_meta_size = max(8, round(line_slot_h * 0.72))
        chosen_font: ImageFont.FreeTypeFont | ImageFont.ImageFont | None = None
        for line in meta_lines:
            candidate_font = _fit_font_size(
                draw,
                line,
                max_width=round(content_w * 0.92),
                max_height=round(line_slot_h * 0.84),
                bold=False,
                initial_size=min_meta_size,
            )
            if chosen_font is None:
                chosen_font = candidate_font
            else:
                # Keep the smaller font size if FreeTypeFont exposes .size
                cur_sz = getattr(chosen_font, "size", 0)
                cand_sz = getattr(candidate_font, "size", 0)
                if cand_sz and cur_sz and cand_sz < cur_sz:
                    chosen_font = candidate_font
        assert chosen_font is not None

        for idx, line in enumerate(meta_lines):
            l_bbox = draw.textbbox((0, 0), line, font=chosen_font)
            lw = l_bbox[2] - l_bbox[0]
            lh = l_bbox[3] - l_bbox[1]
            lx = content_left + (content_w - lw) / 2.0 - l_bbox[0]
            ly = meta_start_y + idx * line_slot_h + (line_slot_h - lh) / 2.0 - l_bbox[1]
            draw.text((lx, ly), line, font=chosen_font, fill=ink)

    return img


def _render_svg_stamp(image_path: Path, px_w: int, px_h: int) -> Image.Image:
    try:
        with pymupdf.open(str(image_path)) as svg_doc:
            pdf_bytes = svg_doc.convert_to_pdf()
    except (pymupdf.FileDataError, RuntimeError, ValueError, OSError) as exc:
        raise InvalidInputError(f"Failed to render SVG stamp '{image_path}': {exc}") from exc

    with pymupdf.open("pdf", pdf_bytes) as tmp_pdf:
        if tmp_pdf.page_count == 0:
            raise InvalidInputError(f"SVG stamp produced empty document: {image_path}")
        page = tmp_pdf[0]
        rect = page.rect
        if rect.width <= 0 or rect.height <= 0:
            raise InvalidInputError(f"SVG stamp has invalid dimensions: {image_path}")
        scale = min(px_w / rect.width, px_h / rect.height)
        mat = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, alpha=True)
        return Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)


def _render_raster_stamp(image_path: Path, px_w: int, px_h: int) -> Image.Image:
    try:
        with Image.open(image_path) as raw:
            transposed = ImageOps.exif_transpose(raw)
            rgba = transposed.convert("RGBA")
            src_w, src_h = rgba.size
            if src_w <= 0 or src_h <= 0:
                raise InvalidInputError(f"Stamp image has invalid dimensions: {image_path}")
            scale = min(px_w / src_w, px_h / src_h)
            target_w = max(1, round(src_w * scale))
            target_h = max(1, round(src_h * scale))
            return rgba.resize((target_w, target_h), resample=Image.Resampling.LANCZOS)
    except InvalidInputError:
        raise
    except (OSError, ValueError) as exc:
        raise InvalidInputError(f"Failed to load image stamp '{image_path}': {exc}") from exc


def _render_image_stamp(spec: StampSpec, px_w: int, px_h: int) -> Image.Image:
    assert spec.image_path is not None
    image_path = spec.image_path
    if not image_path.is_file():
        raise InvalidInputError(f"Stamp image file not found: {image_path}")

    ext = image_path.suffix.lower()
    if ext not in SUPPORTED_STAMP_IMAGE_EXTENSIONS:
        raise UnsupportedFormatError(
            f"Unsupported stamp image extension {ext!r}. "
            f"Supported: {sorted(SUPPORTED_STAMP_IMAGE_EXTENSIONS)}"
        )

    if ext == ".svg":
        return _render_svg_stamp(image_path, px_w, px_h)
    return _render_raster_stamp(image_path, px_w, px_h)


def render_stamp_image(spec: StampSpec, *, dpi: int = DEFAULT_STAMP_DPI) -> Image.Image:
    """Render a ``StampSpec`` to an RGBA Pillow ``Image`` suitable for PDF or GUI preview."""
    valid_dpi = _validate_dpi(dpi)
    px_w = max(1, round(spec.placement.width * valid_dpi / 72.0))
    px_h = max(1, round(spec.placement.height * valid_dpi / 72.0))

    if spec.kind in (StampKind.PRESET, StampKind.TEXT):
        img = _render_text_stamp(spec, px_w, px_h)
    else:
        img = _render_image_stamp(spec, px_w, px_h)

    if spec.replace_from_color is not None and spec.replace_to_color is not None:
        img = _apply_color_replace(
            img,
            spec.replace_from_color,
            spec.replace_to_color,
            spec.replace_tolerance,
        )
    if spec.recolor is not None:
        img = _apply_recolor(img, spec.recolor)

    img = _apply_opacity(img, spec.placement.opacity)

    rotation = spec.placement.rotation % 360.0
    if rotation != 0.0:
        # Placement rotation is clockwise; Pillow's rotate() is counter-clockwise.
        img = img.rotate(-rotation, resample=Image.Resampling.BICUBIC, expand=True)

    return img


def _compute_target_rect(
    placement: StampPlacement,
    rendered_size: tuple[int, int],
    dpi: int,
) -> pymupdf.Rect:
    cx = placement.x + placement.width / 2.0
    cy = placement.y + placement.height / 2.0
    rot_w = rendered_size[0] * 72.0 / dpi
    rot_h = rendered_size[1] * 72.0 / dpi
    return pymupdf.Rect(
        cx - rot_w / 2.0,
        cy - rot_h / 2.0,
        cx + rot_w / 2.0,
        cy + rot_h / 2.0,
    )


def _stamp_description(spec: StampSpec) -> str:
    if spec.kind is StampKind.PRESET and spec.preset is not None:
        return get_preset_stamp_text(spec.preset, spec.lang)
    if spec.kind is StampKind.TEXT and spec.text is not None:
        return spec.text.strip()
    if spec.kind is StampKind.IMAGE and spec.image_path is not None:
        return spec.image_path.name
    return "Stamp"


def _attach_custom_appearance(
    doc: pymupdf.Document,
    annot: pymupdf.Annot,
    stamp_img: Image.Image,
    target_rect: pymupdf.Rect,
) -> None:
    """Replace an annotation's ``/AP /N`` with a Form XObject containing ``stamp_img``."""
    rgba = stamp_img.convert("RGBA")
    img_w, img_h = rgba.size
    rgb_raw = rgba.convert("RGB").tobytes()
    alpha_raw = rgba.getchannel("A").tobytes()

    smask_xref = doc.get_new_xref()
    doc.update_object(
        smask_xref,
        f"<< /Type /XObject /Subtype /Image /Width {img_w} /Height {img_h} "
        f"/ColorSpace /DeviceGray /BitsPerComponent 8 >>",
    )
    doc.update_stream(smask_xref, alpha_raw, compress=True)

    img_xref = doc.get_new_xref()
    doc.update_object(
        img_xref,
        f"<< /Type /XObject /Subtype /Image /Width {img_w} /Height {img_h} "
        f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /SMask {smask_xref} 0 R >>",
    )
    doc.update_stream(img_xref, rgb_raw, compress=True)

    rect_w = target_rect.width
    rect_h = target_rect.height
    form_xref = doc.get_new_xref()
    doc.update_object(
        form_xref,
        f"<< /Type /XObject /Subtype /Form /FormType 1 "
        f"/BBox [0 0 {rect_w:.4f} {rect_h:.4f}] "
        f"/Resources << /XObject << /Im0 {img_xref} 0 R >> >> >>",
    )
    form_stream = f"q {rect_w:.4f} 0 0 {rect_h:.4f} 0 0 cm /Im0 Do Q".encode("ascii")
    doc.update_stream(form_xref, form_stream)

    doc.xref_set_key(annot.xref, "AP", f"<< /N {form_xref} 0 R >>")


def apply_stamps(
    input_path: Path,
    output_path: Path,
    stamps: Sequence[StampSpec],
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Apply one or more stamps to a PDF non-destructively.

    Each stamp with ``as_annotation=True`` is inserted as a real PDF Rubber Stamp
    annotation whose normal appearance stream (``/AP /N``) is replaced with a custom
    Form XObject so viewers render the exact custom/Polish/PNG/SVG artwork and
    ``flatten_pdf(..., FlattenConfig(mode=FlattenMode.VECTOR))`` bakes it cleanly.
    """
    if not stamps:
        raise InvalidInputError("stamps must be a non-empty sequence.")

    resolved_output = ensure_safe_output_path(
        output_path,
        [input_path],
        allow_overwrite=allow_overwrite,
    )

    annot_count = 0
    direct_count = 0
    modified_pages: set[int] = set()

    with open_pdf(input_path, password=password) as doc:
        total_pages = doc.page_count
        for spec in stamps:
            if spec.placement.page_number > total_pages:
                raise InvalidPageRangeError(
                    f"Stamp page_number {spec.placement.page_number} is out of bounds "
                    f"for {total_pages}-page document."
                )

        for spec in stamps:
            stamp_img = render_stamp_image(spec, dpi=DEFAULT_STAMP_DPI)
            target_rect = _compute_target_rect(spec.placement, stamp_img.size, DEFAULT_STAMP_DPI)
            page_idx = spec.placement.page_number - 1
            page = doc[page_idx]

            if spec.as_annotation:
                annot = page.add_stamp_annot(target_rect, stamp=0)
                annot.set_rect(target_rect)
                annot.set_info(title=spec.author, content=_stamp_description(spec))
                _attach_custom_appearance(doc, annot, stamp_img, target_rect)
                annot_count += 1
            else:
                buf = BytesIO()
                stamp_img.save(buf, format="PNG")
                page.insert_image(target_rect, stream=buf.getvalue(), overlay=True)
                direct_count += 1

            modified_pages.add(spec.placement.page_number)

        with atomic_output_path(resolved_output) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "stamps_applied": len(stamps),
        "annotations_added": annot_count,
        "direct_stamps_added": direct_count,
        "pages_modified": len(modified_pages),
    }

    return OperationResult(
        operation="apply_stamps",
        input_paths=(input_path.resolve(),),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )
