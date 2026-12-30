"""Experimental pure-Python detector and non-destructive editor for native PDF objects."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pymupdf

from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.models import OperationResult, OperationStatus

_FONT_CANDIDATES: tuple[str, ...] = (
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/calibri.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


class NativeObjectKind(StrEnum):
    """Kinds of pre-existing objects detected inside a PDF page."""

    TEXT = "text"
    ANNOTATION = "annotation"
    IMAGE = "image"
    VECTOR = "vector"


@dataclass(frozen=True)
class NativePdfObject:
    """Descriptor for an existing PDF element detected on a page."""

    obj_id: str
    page_number: int
    kind: NativeObjectKind
    rect: tuple[float, float, float, float]
    text: str = ""
    font_size: float = 11.0
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    fill_color: tuple[float, float, float] | None = None
    annot_xref: int | None = None
    annot_subtype: str = ""
    image_xref: int | None = None


@dataclass(frozen=True)
class NativeObjectEdit:
    """User edit queued against a detected :class:`NativePdfObject`."""

    obj_id: str
    page_number: int
    kind: NativeObjectKind
    original_rect: tuple[float, float, float, float]
    new_rect: tuple[float, float, float, float]
    new_text: str | None = None
    font_size: float = 11.0
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    bg_fill: tuple[float, float, float] = (1.0, 1.0, 1.0)
    deleted: bool = False
    annot_xref: int | None = None
    image_xref: int | None = None


def _resolve_unicode_fontfile() -> str | None:
    """Return a local TrueType font supporting Polish diacritics, if installed."""
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _int_color_to_rgb(value: object) -> tuple[float, float, float]:
    """Convert PyMuPDF integer ``0xRRGGBB`` color to normalized ``(r, g, b)`` floats."""
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return (
            max(0.0, min(1.0, float(value[0]))),
            max(0.0, min(1.0, float(value[1]))),
            max(0.0, min(1.0, float(value[2]))),
        )
    if isinstance(value, int) and not isinstance(value, bool):
        r = ((value >> 16) & 0xFF) / 255.0
        g = ((value >> 8) & 0xFF) / 255.0
        b = (value & 0xFF) / 255.0
        return (r, g, b)
    return (0.0, 0.0, 0.0)


def _normalize_rect(rect: pymupdf.Rect) -> tuple[float, float, float, float]:
    return (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))


def detect_native_page_objects(
    page: pymupdf.Page,
    *,
    page_number: int = 1,
    include_text: bool = True,
    include_annotations: bool = True,
    include_images: bool = True,
    include_vectors: bool = True,
    max_text: int = 250,
    max_annots: int = 200,
    max_images: int = 80,
    max_vectors: int = 120,
) -> list[NativePdfObject]:
    """Detect pre-existing text blocks, annotations, images, and vector shapes on ``page``."""
    detected: list[NativePdfObject] = []

    if include_text and max_text > 0:
        data = page.get_text("dict") or {}
        text_count = 0
        for b_idx, block in enumerate(data.get("blocks", [])):
            if text_count >= max_text:
                break
            if block.get("type") != 0:
                continue
            lines_out: list[str] = []
            font_sizes: list[float] = []
            color_rgb: tuple[float, float, float] = (0.0, 0.0, 0.0)
            first_color = True
            for line in block.get("lines", []):
                spans_txt: list[str] = []
                for span in line.get("spans", []):
                    t = str(span.get("text", ""))
                    if t:
                        spans_txt.append(t)
                    fs = span.get("size")
                    if isinstance(fs, (int, float)) and fs > 0:
                        font_sizes.append(float(fs))
                    if first_color and "color" in span:
                        color_rgb = _int_color_to_rgb(span.get("color"))
                        first_color = False
                if spans_txt:
                    lines_out.append("".join(spans_txt))
            full_text = "\n".join(lines_out).strip()
            if not full_text:
                continue
            bbox = block.get("bbox", (0.0, 0.0, 0.0, 0.0))
            if len(bbox) != 4:
                continue
            r = pymupdf.Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
            if r.width < 1.0 or r.height < 1.0:
                continue
            avg_fs = sum(font_sizes) / len(font_sizes) if font_sizes else 11.0
            detected.append(
                NativePdfObject(
                    obj_id=f"txt_{b_idx}",
                    page_number=page_number,
                    kind=NativeObjectKind.TEXT,
                    rect=_normalize_rect(r),
                    text=full_text,
                    font_size=round(avg_fs, 2),
                    color=color_rgb,
                )
            )
            text_count += 1

    if include_annotations and max_annots > 0:
        annot_count = 0
        annots = page.annots()
        if annots is not None:
            for a_idx, annot in enumerate(annots):
                if annot_count >= max_annots:
                    break
                r = pymupdf.Rect(annot.rect)
                if r.width < 1.0 or r.height < 1.0:
                    continue
                info = annot.info or {}
                colors = annot.colors or {}
                stroke = colors.get("stroke")
                fill = colors.get("fill")
                subtype_name = ""
                if isinstance(annot.type, tuple) and len(annot.type) >= 2:
                    subtype_name = str(annot.type[1])
                detected.append(
                    NativePdfObject(
                        obj_id=f"ann_{annot.xref if annot.xref else a_idx}",
                        page_number=page_number,
                        kind=NativeObjectKind.ANNOTATION,
                        rect=_normalize_rect(r),
                        text=str(info.get("content", "") or ""),
                        color=_int_color_to_rgb(stroke) if stroke else (0.15, 0.4, 0.8),
                        fill_color=_int_color_to_rgb(fill) if fill else None,
                        annot_xref=int(annot.xref) if annot.xref else None,
                        annot_subtype=subtype_name,
                    )
                )
                annot_count += 1

    if include_images and max_images > 0:
        img_count = 0
        for i_idx, img_info in enumerate(page.get_image_info(xrefs=True) or []):
            if img_count >= max_images:
                break
            bbox = img_info.get("bbox")
            if not bbox or len(bbox) != 4:
                continue
            r = pymupdf.Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
            if r.width < 4.0 or r.height < 4.0:
                continue
            xref_raw = img_info.get("xref", 0)
            xref_val = int(xref_raw) if isinstance(xref_raw, int) and xref_raw > 0 else None
            detected.append(
                NativePdfObject(
                    obj_id=f"img_{xref_val or i_idx}_{i_idx}",
                    page_number=page_number,
                    kind=NativeObjectKind.IMAGE,
                    rect=_normalize_rect(r),
                    image_xref=xref_val,
                )
            )
            img_count += 1

    if include_vectors and max_vectors > 0:
        vec_count = 0
        for d_idx, drawing in enumerate(page.get_drawings() or []):
            if vec_count >= max_vectors:
                break
            rect_raw = drawing.get("rect")
            if rect_raw is None:
                continue
            r = pymupdf.Rect(rect_raw)
            if r.width < 6.0 and r.height < 6.0:
                continue
            if r.width >= page.rect.width * 0.98 and r.height >= page.rect.height * 0.98:
                continue
            stroke = drawing.get("color")
            fill = drawing.get("fill")
            detected.append(
                NativePdfObject(
                    obj_id=f"vec_{d_idx}",
                    page_number=page_number,
                    kind=NativeObjectKind.VECTOR,
                    rect=_normalize_rect(r),
                    color=_int_color_to_rgb(stroke) if stroke else (0.1, 0.1, 0.1),
                    fill_color=_int_color_to_rgb(fill) if fill else None,
                )
            )
            vec_count += 1

    return detected


def _find_matching_annot(
    page: pymupdf.Page,
    annot_xref: int | None,
    orig_rect: pymupdf.Rect,
) -> pymupdf.Annot | None:
    annots = page.annots()
    if annots is None:
        return None
    best: pymupdf.Annot | None = None
    best_overlap = 0.0
    for annot in annots:
        if annot_xref is not None and annot.xref == annot_xref:
            return annot
        inter = pymupdf.Rect(annot.rect) & orig_rect
        if not inter.is_empty:
            area = inter.width * inter.height
            if area > best_overlap:
                best_overlap = area
                best = annot
    return best


def _insert_unicode_textbox(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    text: str,
    *,
    font_size: float,
    color: tuple[float, float, float],
    fontfile: str | None,
) -> None:
    """Insert text supporting Polish diacritics, stepping down font size if needed."""
    pad_rect = pymupdf.Rect(
        rect.x0, rect.y0, max(rect.x0 + 8.0, rect.x1), max(rect.y0 + 8.0, rect.y1)
    )
    fontname = "pedro_uni" if fontfile else "helv"
    cur_size = max(5.0, float(font_size))
    for _ in range(5):
        if fontfile:
            rc = page.insert_textbox(
                pad_rect,
                text,
                fontsize=cur_size,
                fontname=fontname,
                fontfile=fontfile,
                color=color,
            )
        else:
            rc = page.insert_textbox(
                pad_rect,
                text,
                fontsize=cur_size,
                fontname=fontname,
                color=color,
            )
        if rc >= 0:
            return
        cur_size = max(5.0, cur_size * 0.85)
    # Final fallback: expand rect vertically slightly so text is never lost.
    expanded = pymupdf.Rect(pad_rect.x0, pad_rect.y0, pad_rect.x1 + 40.0, pad_rect.y1 + 40.0)
    if fontfile:
        page.insert_textbox(
            expanded,
            text,
            fontsize=cur_size,
            fontname=fontname,
            fontfile=fontfile,
            color=color,
        )
    else:
        page.insert_textbox(
            expanded,
            text,
            fontsize=cur_size,
            fontname=fontname,
            color=color,
        )


def apply_native_object_edits(
    input_pdf: Path,
    output_pdf: Path,
    edits: Sequence[NativeObjectEdit],
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Apply experimental edits to pre-existing native PDF objects into a new PDF file."""
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=allow_overwrite,
    )
    fontfile = _resolve_unicode_fontfile()
    edits_by_page: dict[int, list[NativeObjectEdit]] = {}
    for edit in edits:
        edits_by_page.setdefault(edit.page_number, []).append(edit)

    applied_count = 0
    deleted_count = 0

    with (
        atomic_output_path(resolved_output) as tmp_path,
        open_pdf(input_pdf, password=password) as doc,
    ):
        for page_num, page_edits in edits_by_page.items():
            if not (1 <= page_num <= doc.page_count):
                continue
            page = doc[page_num - 1]

            # 1) Handle native annotations first before redactions alter page stream.
            for edit in page_edits:
                if edit.kind is not NativeObjectKind.ANNOTATION:
                    continue
                orig_r = pymupdf.Rect(*edit.original_rect)
                new_r = pymupdf.Rect(*edit.new_rect)
                annot = _find_matching_annot(page, edit.annot_xref, orig_r)
                if annot is None:
                    continue
                if edit.deleted:
                    page.delete_annot(annot)
                    deleted_count += 1
                    applied_count += 1
                    continue
                annot.set_rect(new_r)
                if edit.new_text is not None:
                    info = dict(annot.info or {})
                    info["content"] = edit.new_text
                    annot.set_info(info)
                annot.set_colors(stroke=edit.color)
                annot.update()
                applied_count += 1

            # 2) Extract image streams before redacting original regions.
            extracted_images: dict[str, bytes] = {}
            for edit in page_edits:
                if edit.kind is NativeObjectKind.IMAGE and not edit.deleted and edit.image_xref:
                    try:
                        img_dict = doc.extract_image(edit.image_xref)
                        if img_dict and img_dict.get("image"):
                            extracted_images[edit.obj_id] = bytes(img_dict["image"])
                    except (pymupdf.FileDataError, RuntimeError, ValueError, KeyError):
                        pass

            # 3) Batch-redact original bounds for text, image, and vector edits.
            pending_text_redacts = False
            pending_img_redacts = False
            pending_vec_redacts = False
            for edit in page_edits:
                if edit.kind is NativeObjectKind.ANNOTATION:
                    continue
                orig_r = pymupdf.Rect(*edit.original_rect)
                page.add_redact_annot(orig_r, fill=edit.bg_fill)
                if edit.kind is NativeObjectKind.TEXT:
                    pending_text_redacts = True
                elif edit.kind is NativeObjectKind.IMAGE:
                    pending_img_redacts = True
                elif edit.kind is NativeObjectKind.VECTOR:
                    pending_vec_redacts = True

            if pending_text_redacts or pending_img_redacts or pending_vec_redacts:
                page.apply_redactions(
                    images=(
                        pymupdf.PDF_REDACT_IMAGE_REMOVE
                        if pending_img_redacts
                        else pymupdf.PDF_REDACT_IMAGE_NONE
                    ),
                    graphics=(
                        pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED
                        if pending_vec_redacts
                        else pymupdf.PDF_REDACT_LINE_ART_NONE
                    ),
                )

            # 4) Re-draw edited non-deleted objects at their new rects.
            for edit in page_edits:
                if edit.kind is NativeObjectKind.ANNOTATION:
                    continue
                if edit.deleted:
                    deleted_count += 1
                    applied_count += 1
                    continue
                new_r = pymupdf.Rect(*edit.new_rect)
                if edit.kind is NativeObjectKind.TEXT:
                    txt = edit.new_text or ""
                    if txt:
                        _insert_unicode_textbox(
                            page,
                            new_r,
                            txt,
                            font_size=edit.font_size,
                            color=edit.color,
                            fontfile=fontfile,
                        )
                    applied_count += 1
                elif edit.kind is NativeObjectKind.IMAGE:
                    img_bytes = extracted_images.get(edit.obj_id)
                    if img_bytes:
                        page.insert_image(new_r, stream=img_bytes, overlay=True)
                    applied_count += 1
                elif edit.kind is NativeObjectKind.VECTOR:
                    page.draw_rect(new_r, color=edit.color, width=1.5)
                    applied_count += 1

        doc.save(tmp_path, garbage=4, deflate=True, clean=True)

    return OperationResult(
        operation="apply_native_object_edits",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics={
            "edits_applied": applied_count,
            "objects_deleted": deleted_count,
            "unicode_font_used": fontfile is not None,
            "output_bytes": resolved_output.stat().st_size,
        },
    )
