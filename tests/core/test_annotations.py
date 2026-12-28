"""Unit tests for pure-Python PDF annotation engine and flatten survival."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    FlattenConfig,
    FlattenMode,
    InvalidInputError,
    InvalidPageRangeError,
    OperationStatus,
    Point2D,
    apply_annotations,
    flatten_pdf,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


def test_apply_all_annotation_kinds_and_flatten(tmp_path: Path) -> None:
    src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=2)
    orig_bytes = src.read_bytes()
    annotated = tmp_path / "annotated.pdf"
    flat_vec = tmp_path / "flat_vec.pdf"
    flat_ras = tmp_path / "flat_ras.pdf"

    specs = [
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.TEXT,
            x=50,
            y=60,
            width=160,
            height=40,
            text="Check beam B2",
            font_size=11,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.CALLOUT,
            x=260,
            y=120,
            width=150,
            height=44,
            text="Revision needed",
            anchor=Point2D(200, 180),
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.ARROW,
            points=(Point2D(50, 220), Point2D(220, 260)),
            line_width=2.0,
        ),
        AnnotationSpec(
            page_number=2,
            kind=AnnotationKind.HIGHLIGHT,
            x=60,
            y=80,
            width=200,
            height=24,
            opacity=0.35,
        ),
        AnnotationSpec(
            page_number=2,
            kind=AnnotationKind.NOTE,
            x=300,
            y=120,
            text="Sticky comment",
            author="QA",
        ),
    ]

    res = apply_annotations(src, annotated, specs)
    assert res.status is OperationStatus.SUCCESS
    assert res.metrics["annotations_applied"] == 5
    assert res.metrics["pages_annotated"] == 2
    assert src.read_bytes() == orig_bytes

    with pymupdf.open(annotated) as doc:
        # Page 1: text + callout + leader + arrow = 4 annots
        assert len(list(doc[0].annots() or [])) == 4
        # Page 2: highlight + note = 2 annots
        assert len(list(doc[1].annots() or [])) == 2

    res_vec = flatten_pdf(annotated, flat_vec, FlattenConfig(mode=FlattenMode.VECTOR))
    assert res_vec.status is OperationStatus.SUCCESS
    with pymupdf.open(flat_vec) as doc:
        assert len(list(doc[0].annots() or [])) == 0
        assert len(list(doc[1].annots() or [])) == 0

    res_ras = flatten_pdf(
        annotated, flat_ras, FlattenConfig(mode=FlattenMode.RASTER, raster_dpi=100)
    )
    assert res_ras.status is OperationStatus.SUCCESS
    with pymupdf.open(flat_ras) as doc:
        assert len(list(doc[0].annots() or [])) == 0


def test_annotation_validation_errors(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError):
        AnnotationSpec(page_number=1, kind=AnnotationKind.ARROW, points=(Point2D(0, 0),))
    with pytest.raises(InvalidInputError):
        AnnotationSpec(page_number=1, kind=AnnotationKind.TEXT, width=0, height=20)
    with pytest.raises(InvalidInputError):
        AnnotationSpec(page_number=1, kind=AnnotationKind.HIGHLIGHT, opacity=1.5)

    src = create_multipage_pdf(tmp_path / "one.pdf", num_pages=1)
    with pytest.raises(InvalidPageRangeError):
        apply_annotations(
            src,
            tmp_path / "bad.pdf",
            [AnnotationSpec(page_number=5, kind=AnnotationKind.NOTE, x=10, y=10, text="x")],
        )


def test_annotation_typography_and_transparent_bg(tmp_path: Path) -> None:
    from pedro_editor.core import TextAlign

    src = create_multipage_pdf(tmp_path / "typo.pdf", num_pages=1)
    out = tmp_path / "typo_out.pdf"
    specs = [
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.TEXT,
            x=40,
            y=40,
            width=180,
            height=50,
            text="Centered Bold",
            font_family="Segoe UI",
            bold=True,
            italic=True,
            underline=True,
            text_align=TextAlign.CENTER,
            bg_opacity=0.0,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.CALLOUT,
            x=240,
            y=100,
            width=160,
            height=46,
            text="Right note",
            anchor=Point2D(200, 140),
            text_align=TextAlign.RIGHT,
            bg_opacity=0.5,
        ),
    ]
    res = apply_annotations(src, out, specs)
    assert res.status is OperationStatus.SUCCESS
    with pymupdf.open(out) as doc:
        assert len(list(doc[0].annots() or [])) == 3

    with pytest.raises(InvalidInputError):
        AnnotationSpec(page_number=1, kind=AnnotationKind.TEXT, bg_opacity=1.5)


def test_freehand_highlight_ink_annotation_and_flatten(tmp_path: Path) -> None:
    src = create_multipage_pdf(tmp_path / "ink_src.pdf", num_pages=1)
    out = tmp_path / "ink_out.pdf"
    flat = tmp_path / "ink_flat.pdf"

    spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.HIGHLIGHT,
        points=(Point2D(40, 80), Point2D(120, 85), Point2D(200, 90)),
        line_width=18.0,
        fill_color=(1.0, 0.9, 0.1),
        opacity=0.35,
    )
    res = apply_annotations(src, out, [spec])
    assert res.status is OperationStatus.SUCCESS
    with pymupdf.open(out) as doc:
        page = doc[0]
        annots = list(page.annots() or [])
        assert len(annots) == 1
        assert annots[0].type[1] == "Ink"

    res_flat = flatten_pdf(out, flat, FlattenConfig(mode=FlattenMode.VECTOR))
    assert res_flat.status is OperationStatus.SUCCESS
    with pymupdf.open(flat) as doc:
        assert len(list(doc[0].annots() or [])) == 0
