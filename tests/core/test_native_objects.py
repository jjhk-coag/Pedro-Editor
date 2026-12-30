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
