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


def test_extended_comments_shapes_cloud_and_flatten(tmp_path: Path) -> None:
    from pedro_editor.core import (
        LineStyle,
        build_revision_cloud_points,
        instantiate_custom_shape_points,
        normalize_custom_shape_points,
        regular_polygon_points,
    )

    src = create_multipage_pdf(tmp_path / "ext_src.pdf", num_pages=1)
    out = tmp_path / "ext_out.pdf"
    flat = tmp_path / "ext_flat.pdf"

    pent = regular_polygon_points(120.0, 120.0, 40.0, 40.0, 5)
    assert len(pent) == 5
    cloud_pts = build_revision_cloud_points(pent, arc_span=14.0)
    assert len(cloud_pts) > len(pent)

    norm = normalize_custom_shape_points(pent)
    reinst = instantiate_custom_shape_points(norm, 50.0, 50.0, 100.0, 80.0)
    assert len(reinst) == 5

    specs = [
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.TYPEWRITER,
            x=20,
            y=20,
            width=120,
            height=24,
            text="Plain typewriter",
            bg_opacity=0.0,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(20, 60), Point2D(180, 60)),
            line_style=LineStyle.DASHED,
            line_width=2.0,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.UNDERLINE,
            x=20,
            y=80,
            width=120,
            height=14,
            color=(0.1, 0.4, 0.9),
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.STRIKETHROUGH,
            x=20,
            y=100,
            width=120,
            height=14,
            color=(0.9, 0.1, 0.1),
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.PENCIL,
            points=(Point2D(20, 130), Point2D(40, 140), Point2D(80, 135)),
            line_width=2.5,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.POLYLINE,
            points=(Point2D(20, 160), Point2D(60, 190), Point2D(120, 160)),
            line_style=LineStyle.DOTTED,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.RECT,
            x=200,
            y=20,
            width=80,
            height=50,
            rotation=20.0,
            fill_color=(0.9, 0.95, 1.0),
            bg_opacity=0.4,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.ELLIPSE,
            x=200,
            y=90,
            width=80,
            height=50,
            rotation=0.0,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.POLYGON,
            x=200,
            y=160,
            width=70,
            height=70,
            sides=6,
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.CLOUD,
            x=300,
            y=20,
            width=100,
            height=60,
            color=(0.85, 0.1, 0.1),
        ),
    ]
    res = apply_annotations(src, out, specs)
    assert res.status is OperationStatus.SUCCESS
    assert res.metrics["annotations_applied"] == len(specs)
    with pymupdf.open(out) as doc:
        page = doc[0]
        assert len(list(page.annots() or [])) == len(specs)

    res_flat = flatten_pdf(out, flat, FlattenConfig(mode=FlattenMode.VECTOR))
    assert res_flat.status is OperationStatus.SUCCESS
    with pymupdf.open(flat) as doc:
        page = doc[0]
        assert len(list(page.annots() or [])) == 0


def test_angle_measurement_and_custom_shape_library(tmp_path: Path) -> None:
    from pedro_editor.core import (
        CustomShapeDefinition,
        CustomShapeLibrary,
        MeasurementKind,
        MeasurementSpec,
        apply_measurements,
        compute_angle,
    )

    # 90°, 180°, 45°
    assert compute_angle(Point2D(10, 0), Point2D(0, 0), Point2D(0, 10)).value_in_unit == (
        pytest.approx(90.0)
    )
    assert compute_angle(Point2D(-10, 0), Point2D(0, 0), Point2D(10, 0)).value_in_unit == (
        pytest.approx(180.0)
    )
    assert compute_angle(Point2D(10, 0), Point2D(0, 0), Point2D(10, 10)).formatted == "45.0°"

    src = create_multipage_pdf(tmp_path / "ang_src.pdf", num_pages=1)
    out = tmp_path / "ang_out.pdf"
    spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.ANGLE,
        points=(Point2D(100, 100), Point2D(50, 100), Point2D(50, 150)),
        comment="Corner",
    )
    res = apply_measurements(src, out, [spec])
    assert res.status is OperationStatus.SUCCESS
    with pymupdf.open(out) as doc:
        page = doc[0]
        annots = list(page.annots() or [])
        assert len(annots) == 2
        assert any("90.0°" in a.info.get("content", "") for a in annots)

    # Custom shape JSON persistence
    store = tmp_path / "custom_shapes.json"
    lib = CustomShapeLibrary(storage_path=store)
    initial_count = len(lib.list_shapes())
    lib.save_shape(
        CustomShapeDefinition(
            name="My Triangle",
            norm_points=((0.5, 0.0), (1.0, 1.0), (0.0, 1.0)),
            closed=True,
            default_width_pt=80.0,
            default_height_pt=70.0,
        )
    )
    assert store.is_file()
    lib2 = CustomShapeLibrary(storage_path=store)
    assert len(lib2.list_shapes()) == initial_count + 1
    assert lib2.get_shape("My Triangle") is not None
    assert lib2.delete_shape("My Triangle") is True
    assert lib2.get_shape("My Triangle") is None

