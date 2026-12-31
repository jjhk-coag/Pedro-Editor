"""Experimental pure-Python detector and non-destructive editor for native PDF objects."""

from __future__ import annotations

import math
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
    shape_kind: str = ""
    points: tuple[tuple[float, float], ...] = ()
    line_width: float = 1.5
    fill_opacity: float | None = None
    bold: bool = False
    italic: bool = False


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


def _normalize_clip_rect(
    clip_rect: tuple[float, float, float, float] | None,
) -> pymupdf.Rect | None:
    if clip_rect is None:
        return None
    x0, y0, x1, y1 = (
        float(clip_rect[0]),
        float(clip_rect[1]),
        float(clip_rect[2]),
        float(clip_rect[3]),
    )
    rect = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if rect.is_empty or rect.width < 1.0 or rect.height < 1.0:
        return pymupdf.Rect()
    return rect


def _rects_intersect_inclusive(r: pymupdf.Rect, clip: pymupdf.Rect) -> bool:
    """Return True if ``r`` overlaps ``clip``, including zero-width/zero-height lines."""
    return (
        float(r.x0) <= float(clip.x1)
        and float(r.x1) >= float(clip.x0)
        and float(r.y0) <= float(clip.y1)
        and float(r.y1) >= float(clip.y0)
    )


def _pt_dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _append_unique_pt(
    pts: list[tuple[float, float]],
    pt: tuple[float, float],
    tol: float = 0.25,
) -> None:
    if not pts or _pt_dist(pts[-1], pt) > tol:
        pts.append(pt)


def _sample_cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 6,
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = (
            mt * mt * mt * p0[0]
            + 3.0 * mt * mt * t * p1[0]
            + 3.0 * mt * t * t * p2[0]
            + t * t * t * p3[0]
        )
        y = (
            mt * mt * mt * p0[1]
            + 3.0 * mt * mt * t * p1[1]
            + 3.0 * mt * t * t * p2[1]
            + t * t * t * p3[1]
        )
        out.append((x, y))
    return out


def _is_axis_aligned_rect_points(pts: Sequence[tuple[float, float]], tol: float = 0.75) -> bool:
    if len(pts) != 4:
        return False
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    if (max_x - min_x) < 1.0 or (max_y - min_y) < 1.0:
        return False
    for i in range(4):
        a = pts[i]
        b = pts[(i + 1) % 4]
        dx = abs(b[0] - a[0])
        dy = abs(b[1] - a[1])
        if dx > tol and dy > tol:
            return False
    return True


def _extract_vector_geometry(
    drawing: dict[str, object],
    rect: pymupdf.Rect,
) -> tuple[str, tuple[tuple[float, float], ...]]:
    """Classify a PyMuPDF drawing into ``line``/``polyline``/``rect``/``polygon`` + points."""
    raw_items = drawing.get("items")
    items: list[object] = list(raw_items) if isinstance(raw_items, (list, tuple)) else []
    if not items:
        return ("rect", ())

    if len(items) == 1:
        first = items[0]
        if isinstance(first, (list, tuple)) and len(first) >= 2:
            op = first[0]
            if op == "re":
                return ("rect", ())
            if op == "l" and len(first) >= 3:
                p1, p2 = first[1], first[2]
                return (
                    "line",
                    ((float(p1.x), float(p1.y)), (float(p2.x), float(p2.y))),
                )
            if op == "qu":
                quad = first[1]
                qpts = (
                    (float(quad.ul.x), float(quad.ul.y)),
                    (float(quad.ur.x), float(quad.ur.y)),
                    (float(quad.lr.x), float(quad.lr.y)),
                    (float(quad.ll.x), float(quad.ll.y)),
                )
                if _is_axis_aligned_rect_points(qpts):
                    return ("rect", ())
                return ("polygon", qpts)

    pts: list[tuple[float, float]] = []
    has_only_re = True
    for item in items:
        if not isinstance(item, (list, tuple)) or not item:
            continue
        op = item[0]
        if op != "re":
            has_only_re = False
        if op == "l" and len(item) >= 3:
            p1, p2 = item[1], item[2]
            _append_unique_pt(pts, (float(p1.x), float(p1.y)))
            _append_unique_pt(pts, (float(p2.x), float(p2.y)))
        elif op == "c" and len(item) >= 5:
            p0 = (float(item[1].x), float(item[1].y))
            p1 = (float(item[2].x), float(item[2].y))
            p2 = (float(item[3].x), float(item[3].y))
            p3 = (float(item[4].x), float(item[4].y))
            _append_unique_pt(pts, p0)
            for sp in _sample_cubic_bezier(p0, p1, p2, p3):
                _append_unique_pt(pts, sp)
        elif op == "re" and len(item) >= 2:
            r_it = pymupdf.Rect(item[1])
            for corner in (
                (float(r_it.x0), float(r_it.y0)),
                (float(r_it.x1), float(r_it.y0)),
                (float(r_it.x1), float(r_it.y1)),
                (float(r_it.x0), float(r_it.y1)),
            ):
                _append_unique_pt(pts, corner)
        elif op == "qu" and len(item) >= 2:
            quad = item[1]
            for corner in (
                (float(quad.ul.x), float(quad.ul.y)),
                (float(quad.ur.x), float(quad.ur.y)),
                (float(quad.lr.x), float(quad.lr.y)),
                (float(quad.ll.x), float(quad.ll.y)),
            ):
                _append_unique_pt(pts, corner)

    if has_only_re:
        return ("rect", ())
    if len(pts) < 2:
        if rect.width >= 1.0 and rect.height >= 1.0:
            return ("rect", ())
        return ("line", ((float(rect.x0), float(rect.y0)), (float(rect.x1), float(rect.y1))))

    explicitly_closed = bool(drawing.get("closePath"))
    has_fill = drawing.get("fill") is not None
    ends_match = len(pts) >= 3 and _pt_dist(pts[0], pts[-1]) <= 1.0
    if ends_match:
        pts.pop()
    is_closed = explicitly_closed or ends_match or (has_fill and len(pts) >= 3)

    if len(pts) == 2 and not is_closed:
        return ("line", (pts[0], pts[1]))
    if is_closed and _is_axis_aligned_rect_points(pts):
        return ("rect", ())
    if is_closed and len(pts) >= 3:
        return ("polygon", tuple(pts))
    return ("polyline", tuple(pts))


def extract_native_image_png(
    doc: pymupdf.Document,
    image_xref: int | None,
    *,
    page: pymupdf.Page | None = None,
    fallback_rect: tuple[float, float, float, float] | None = None,
) -> bytes | None:
    """Extract a native PDF image to lossless PNG bytes without Qt dependencies."""
    if image_xref and image_xref > 0:
        try:
            pix = pymupdf.Pixmap(doc, int(image_xref))
            info = doc.extract_image(int(image_xref)) or {}
            smask_xref = info.get("smask")
            if isinstance(smask_xref, int) and smask_xref > 0:
                try:
                    mask_pix = pymupdf.Pixmap(doc, smask_xref)
                    if pix.alpha:
                        pix = pymupdf.Pixmap(pix, 0)
                    if pix.colorspace is None or pix.n - pix.alpha not in (1, 3):
                        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                    pix = pymupdf.Pixmap(pix, mask_pix)
                except (RuntimeError, ValueError, pymupdf.FileDataError):
                    pass
            if pix.colorspace is None or pix.n - pix.alpha not in (1, 3):
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            return bytes(pix.tobytes("png"))
        except (pymupdf.FileDataError, RuntimeError, ValueError, KeyError):
            pass

    if page is not None and fallback_rect is not None:
        clip = _normalize_clip_rect(fallback_rect)
        if clip is not None and not clip.is_empty:
            try:
                pix = page.get_pixmap(clip=clip, dpi=200, alpha=False)
                return bytes(pix.tobytes("png"))
            except (RuntimeError, ValueError):
                pass
    return None


def detect_native_page_objects(
    page: pymupdf.Page,
    *,
    page_number: int = 1,
    include_text: bool = True,
    include_annotations: bool = True,
    include_images: bool = True,
    include_vectors: bool = True,
    clip_rect: tuple[float, float, float, float] | None = None,
    max_text: int = 250,
    max_annots: int = 200,
    max_images: int = 80,
    max_vectors: int = 120,
) -> list[NativePdfObject]:
    """Detect pre-existing text blocks, annotations, images, and vector shapes on ``page``.

    When ``clip_rect=(x0, y0, x1, y1)`` is given, detection is restricted strictly to
    elements intersecting that page region.
    """
    clip = _normalize_clip_rect(clip_rect)
    if clip_rect is not None and (clip is None or clip.is_empty):
        return []

    detected: list[NativePdfObject] = []

    if include_text and max_text > 0:
        data = (
            page.get_text("dict", clip=clip) if clip is not None else page.get_text("dict")
        ) or {}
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
            bold_votes = 0
            italic_votes = 0
            span_count = 0
            span_rects: list[pymupdf.Rect] = []
            for line in block.get("lines", []):
                spans_txt: list[str] = []
                for span in line.get("spans", []):
                    t = str(span.get("text", ""))
                    if t:
                        spans_txt.append(t)
                        span_count += 1
                        flags = int(span.get("flags", 0) or 0)
                        if flags & 16:
                            bold_votes += 1
                        if flags & 2:
                            italic_votes += 1
                        sb = span.get("bbox")
                        if sb and len(sb) == 4:
                            span_rects.append(
                                pymupdf.Rect(
                                    float(sb[0]), float(sb[1]), float(sb[2]), float(sb[3])
                                )
                            )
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
            if span_rects:
                r = pymupdf.Rect(span_rects[0])
                for sr in span_rects[1:]:
                    r |= sr
            else:
                bbox = block.get("bbox", (0.0, 0.0, 0.0, 0.0))
                if len(bbox) != 4:
                    continue
                r = pymupdf.Rect(
                    float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
                )
            if r.width < 1.0 or r.height < 1.0:
                continue
            if clip is not None and not _rects_intersect_inclusive(r, clip):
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
                    bold=(span_count > 0 and bold_votes * 2 >= span_count),
                    italic=(span_count > 0 and italic_votes * 2 >= span_count),
                )
            )
            text_count += 1

    annot_rects: list[pymupdf.Rect] = []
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
                if clip is not None and not _rects_intersect_inclusive(r, clip):
                    continue
                annot_rects.append(r)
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
            if clip is not None and not _rects_intersect_inclusive(r, clip):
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
            if clip is not None and not _rects_intersect_inclusive(r, clip):
                continue
            if annot_rects and any(
                float(r.x0) >= float(ar.x0) - 1.0
                and float(r.y0) >= float(ar.y0) - 1.0
                and float(r.x1) <= float(ar.x1) + 1.0
                and float(r.y1) <= float(ar.y1) + 1.0
                for ar in annot_rects
            ):
                continue
            stroke = drawing.get("color")
            fill = drawing.get("fill")
            fill_rgb = _int_color_to_rgb(fill) if fill is not None else None
            if stroke is not None:
                stroke_rgb = _int_color_to_rgb(stroke)
            elif fill_rgb is not None:
                stroke_rgb = fill_rgb
            else:
                stroke_rgb = (0.1, 0.1, 0.1)
            raw_w = drawing.get("width")
            line_w = (
                max(0.5, min(20.0, float(raw_w)))
                if isinstance(raw_w, (int, float)) and not isinstance(raw_w, bool) and raw_w > 0
                else 1.5
            )
            raw_fill_op = drawing.get("fill_opacity")
            fill_op = (
                max(0.0, min(1.0, float(raw_fill_op)))
                if isinstance(raw_fill_op, (int, float)) and not isinstance(raw_fill_op, bool)
                else None
            )
            shape_kind, pts = _extract_vector_geometry(drawing, r)
            detected.append(
                NativePdfObject(
                    obj_id=f"vec_{d_idx}",
                    page_number=page_number,
                    kind=NativeObjectKind.VECTOR,
                    rect=_normalize_rect(r),
                    color=stroke_rgb,
                    fill_color=fill_rgb,
                    shape_kind=shape_kind,
                    points=pts,
                    line_width=round(line_w, 2),
                    fill_opacity=fill_op,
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
