"""Tests for experimental native PDF object detection, editing, and blank PDF creation."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core import (
    CompressionConfig,
    NativeObjectEdit,
    NativeObjectKind,
    OperationStatus,
    apply_native_object_edits,
    compress_pdf,
    create_blank_pdf,
    detect_native_page_objects,
    estimate_compressed_size,
    quality_percent_to_params,
)
from tests.fixtures.pdf_factory import create_image_heavy_pdf


def test_create_blank_pdf_dimensions_and_pages(tmp_path: Path) -> None:
    out = tmp_path / "blank_a3.pdf"
    res = create_blank_pdf(out, width_pt=841.89, height_pt=1190.55, page_count=3)
    assert res.status is OperationStatus.SUCCESS
    assert out.is_file()
    with pymupdf.open(out) as doc:
        assert doc.page_count == 3
        assert doc[0].rect.width == pytest.approx(841.89, abs=0.5)
        assert doc[0].rect.height == pytest.approx(1190.55, abs=0.5)


def test_detect_and_edit_native_text_and_annotation_non_destructive(tmp_path: Path) -> None:
    src = tmp_path / "native_src.pdf"
    dst = tmp_path / "native_dst.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 80), "Hello native world", fontsize=14)
        annot = page.add_text_annot((60, 140), "Old note")
        annot.update()
        page.draw_rect(pymupdf.Rect(60, 200, 180, 250), color=(0.1, 0.3, 0.8), width=2)
        doc.save(src)

    with pymupdf.open(src) as doc:
        objs = detect_native_page_objects(doc[0], page_number=1)

    kinds = {o.kind for o in objs}
    assert NativeObjectKind.TEXT in kinds
    assert NativeObjectKind.ANNOTATION in kinds
    assert NativeObjectKind.VECTOR in kinds

    txt_obj = next(o for o in objs if o.kind is NativeObjectKind.TEXT)
    ann_obj = next(o for o in objs if o.kind is NativeObjectKind.ANNOTATION)
    edits = [
        NativeObjectEdit(
            obj_id=txt_obj.obj_id,
            page_number=1,
            kind=NativeObjectKind.TEXT,
            original_rect=txt_obj.rect,
            new_rect=(txt_obj.rect[0], txt_obj.rect[1], txt_obj.rect[2] + 80, txt_obj.rect[3] + 20),
            new_text="Zmieniony tekst żółć",
            font_size=13.0,
            color=(0.0, 0.2, 0.5),
        ),
        NativeObjectEdit(
            obj_id=ann_obj.obj_id,
            page_number=1,
            kind=NativeObjectKind.ANNOTATION,
            original_rect=ann_obj.rect,
            new_rect=ann_obj.rect,
            deleted=True,
            annot_xref=ann_obj.annot_xref,
        ),
    ]
    res = apply_native_object_edits(src, dst, edits)
    assert res.status is OperationStatus.SUCCESS
    assert res.metrics["edits_applied"] == 2
    assert res.metrics["objects_deleted"] == 1

    # Original file remains untouched
    with pymupdf.open(src) as orig:
        assert "Hello native world" in orig[0].get_text()
        assert len(list(orig[0].annots() or [])) == 1

    # Output contains edited text and removed annotation
    with pymupdf.open(dst) as edited:
        extracted = edited[0].get_text().replace("\xa0", " ")
        assert "Zmieniony tekst żółć" in extracted
        assert "Hello native world" not in extracted
        assert len(list(edited[0].annots() or [])) == 0


def test_compression_quality_slider_estimate_and_target_max_bytes(tmp_path: Path) -> None:
    d_low, q_low = quality_percent_to_params(15)
    d_mid, q_mid = quality_percent_to_params(55)
    d_hi, q_hi = quality_percent_to_params(95)
    assert d_low < d_mid < d_hi
    assert q_low < q_mid < q_hi

    src = create_image_heavy_pdf(tmp_path / "img_heavy.pdf")
    orig_size = src.stat().st_size

    est_hi = estimate_compressed_size(src, CompressionConfig(quality_percent=90))
    est_lo = estimate_compressed_size(src, CompressionConfig(quality_percent=20))
    assert est_hi.original_bytes == orig_size
    assert est_lo.estimated_bytes <= est_hi.estimated_bytes

    # Target max size smaller than original triggers binary search
    target_limit = max(2048, int(orig_size * 0.45))
    dst = tmp_path / "compressed_target.pdf"
    res = compress_pdf(src, dst, CompressionConfig(target_max_bytes=target_limit))
    assert dst.is_file()
    assert "target_max_bytes" in res.metrics
    assert "auto_quality_percent" in res.metrics
    assert int(res.metrics["size_after_bytes"]) <= orig_size


def test_detect_native_objects_clip_rect_and_vector_geometry(tmp_path: Path) -> None:
    """clip_rect strictly filters text/vectors/images/annots and extracts vector geometry."""
    from pedro_editor.core.native_objects import extract_native_image_png

    src = tmp_path / "clipped_native.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        # Inside top-left region (40..280, 40..460)
        page.insert_text((60, 80), "Inside region text", fontsize=13)
        page.draw_line((60, 140), (220, 140), color=(0.8, 0.1, 0.1), width=2.5)
        page.draw_polyline(
            [(60, 190), (130, 220), (210, 185)],
            color=(0.1, 0.6, 0.2),
            width=1.8,
        )
        page.draw_rect(
            pymupdf.Rect(60, 250, 190, 310),
            color=(0.1, 0.2, 0.8),
            fill=(0.85, 0.9, 1.0),
            width=2.0,
        )
        page.draw_polyline(
            [(60, 350), (160, 350), (110, 420)],
            closePath=True,
            color=(0.5, 0.1, 0.6),
            fill=(0.95, 0.85, 1.0),
            width=1.6,
        )
        annot_in = page.add_text_annot((220, 260), "Inside note")
        annot_in.update()

        # Outside region (bottom-right)
        page.insert_text((360, 680), "Outside far text", fontsize=14)
        page.draw_rect(pymupdf.Rect(360, 720, 520, 780), color=(0.2, 0.2, 0.2), width=2.0)
        annot_out = page.add_text_annot((420, 640), "Outside note")
        annot_out.update()

        # Embed a small synthetic PNG image inside region
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 24, 24), 0)
        pix.set_rect(pix.irect, (220, 90, 40))
        page.insert_image(pymupdf.Rect(200, 70, 260, 120), stream=pix.tobytes("png"))
        doc.save(src)

    with pymupdf.open(src) as doc:
        page = doc[0]
        # Text-only inside clip
        text_objs = detect_native_page_objects(
            page,
            page_number=1,
            include_text=True,
            include_annotations=False,
            include_images=False,
            include_vectors=False,
            clip_rect=(40.0, 40.0, 280.0, 460.0),
        )
        assert len(text_objs) == 1
        assert "Inside region text" in text_objs[0].text
        assert all("Outside" not in o.text for o in text_objs)

        # Objects-only inside clip
        obj_objs = detect_native_page_objects(
            page,
            page_number=1,
            include_text=False,
            include_annotations=True,
            include_images=True,
            include_vectors=True,
            clip_rect=(40.0, 40.0, 280.0, 460.0),
        )
        annots = [o for o in obj_objs if o.kind is NativeObjectKind.ANNOTATION]
        images = [o for o in obj_objs if o.kind is NativeObjectKind.IMAGE]
        vectors = [o for o in obj_objs if o.kind is NativeObjectKind.VECTOR]
        assert len(annots) == 1
        assert annots[0].text == "Inside note"
        assert len(images) == 1
        png_bytes = extract_native_image_png(
            doc, images[0].image_xref, page=page, fallback_rect=images[0].rect
        )
        assert png_bytes is not None and png_bytes.startswith(b"\x89PNG")

        shape_kinds = {v.shape_kind for v in vectors}
        assert {"line", "polyline", "rect", "polygon"}.issubset(shape_kinds)

        line_v = next(v for v in vectors if v.shape_kind == "line")
        assert len(line_v.points) == 2
        assert line_v.line_width == pytest.approx(2.5, abs=0.1)

        poly_v = next(v for v in vectors if v.shape_kind == "polyline")
        assert len(poly_v.points) == 3
        assert poly_v.line_width == pytest.approx(1.8, abs=0.1)

        rect_v = next(v for v in vectors if v.shape_kind == "rect")
        assert rect_v.fill_color is not None
        assert rect_v.line_width == pytest.approx(2.0, abs=0.1)

        pgon_v = next(v for v in vectors if v.shape_kind == "polygon")
        assert len(pgon_v.points) == 3
        assert pgon_v.fill_color is not None

        # Empty region yields zero objects
        empty_objs = detect_native_page_objects(
            page, page_number=1, clip_rect=(300.0, 50.0, 550.0, 200.0)
        )
        assert empty_objs == []


def test_native_objects_module_has_zero_qt_imports() -> None:
    """Golden rule: core/native_objects.py must have zero Qt/PySide6 imports."""
    import ast
    import inspect

    import pedro_editor.core.native_objects as mod

    tree = ast.parse(inspect.getsource(mod))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not any("PySide" in name or "PyQt" in name or "Qt" in name for name in imported)


