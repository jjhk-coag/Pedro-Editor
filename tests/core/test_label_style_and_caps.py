"""Comprehensive unit and PDF rendering tests for LabelStyle and LineEndStyle."""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pymupdf
import pytest

import pedro_editor.core as core_pkg
from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    FlattenConfig,
    FlattenMode,
    InvalidInputError,
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    LineEndStyle,
    LineStyle,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationStatus,
    Point2D,
    ScaleCalibration,
    apply_annotations,
    apply_measurements,
    effective_line_caps,
    flatten_pdf,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


def _render_clip_rgb(
    pdf_path: Path,
    *,
    page_index: int = 0,
    clip: tuple[float, float, float, float] | None = None,
    dpi: int = 144,
) -> np.ndarray:
    """Rasterize a PDF page (or clipped region) to an HxWx3 uint8 array."""
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index]
        clip_rect = pymupdf.Rect(*clip) if clip is not None else None
        pix = page.get_pixmap(dpi=dpi, clip=clip_rect, alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()


def _create_blank_pdf(path: Path, width: float = 500.0, height: float = 400.0) -> Path:
    """Create a clean single-page white PDF for pixel-accurate rendering checks."""
    doc = pymupdf.open()
    doc.new_page(width=width, height=height)
    doc.save(path)
    doc.close()
    return path


class TestEnumsAndExports:
    def test_core_reexports_and_all(self) -> None:
        expected = {
            "LabelShape",
            "LabelBorderStyle",
            "LineEndStyle",
            "LabelStyle",
            "effective_line_caps",
        }
        assert expected.issubset(set(core_pkg.__all__))
        for name in expected:
            assert hasattr(core_pkg, name)

    def test_enum_members(self) -> None:
        assert [m.value for m in LabelShape] == [
            "rect",
            "rounded",
            "pill",
            "hexagon",
            "bubble",
            "underline_only",
            "none",
        ]
        assert [m.value for m in LabelBorderStyle] == [
            "none",
            "solid",
            "dashed",
            "dotted",
            "double",
        ]
        assert [m.value for m in LineEndStyle] == [
            "none",
            "butt",
            "closed_arrow",
            "open_arrow",
            "tick",
            "dot",
            "diamond",
        ]

    def test_zero_qt_imports_in_core_modules(self) -> None:
        core_dir = Path(core_pkg.__file__).resolve().parent
        for py_file in (
            core_dir / "measure.py",
            core_dir / "annotations.py",
            core_dir / "__init__.py",
        ):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not alias.name.startswith("PySide6")
                        assert not alias.name.startswith("PyQt")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert not node.module.startswith("PySide6")
                    assert not node.module.startswith("PyQt")


class TestLabelStyleValidation:
    def test_defaults_and_immutability(self) -> None:
        style = LabelStyle()
        assert style.shape is LabelShape.RECT
        assert style.opacity == pytest.approx(1.0)
        assert style.bg_enabled is True
        assert style.bg_color == (1.0, 1.0, 0.94)
        assert style.bg_opacity == pytest.approx(0.93)
        assert style.border_style is LabelBorderStyle.SOLID
        assert style.border_width == pytest.approx(1.0)
        assert style.border_color is None
        assert style.text_color is None
        assert style.font_size == pytest.approx(9.5)
        assert style.bold is True
        assert style.italic is False
        assert style.align_with_line is False
        assert style.offset_x == pytest.approx(0.0)
        assert style.offset_y == pytest.approx(0.0)
        assert style.show_leader is True
        assert style.show_value is True

        with pytest.raises(FrozenInstanceError):
            style.opacity = 0.5  # type: ignore[misc]

    def test_string_enum_coercion(self) -> None:
        for shape in LabelShape:
            s = LabelStyle(shape=shape.value)  # type: ignore[arg-type]
            assert s.shape is shape
        for bstyle in LabelBorderStyle:
            s = LabelStyle(border_style=bstyle.value)  # type: ignore[arg-type]
            assert s.border_style is bstyle

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"shape": "triangle"},
            {"shape": 42},
            {"border_style": "wavy"},
            {"border_style": None},
            {"opacity": 0.04},
            {"opacity": 0.0},
            {"opacity": 1.05},
            {"opacity": float("nan")},
            {"opacity": True},
            {"bg_opacity": -0.01},
            {"bg_opacity": 1.1},
            {"bg_opacity": float("inf")},
            {"bg_opacity": False},
            {"border_width": 0.0},
            {"border_width": -1.0},
            {"border_width": float("nan")},
            {"border_width": True},
            {"font_size": 4.9},
            {"font_size": 48.1},
            {"font_size": float("nan")},
            {"font_size": True},
            {"bg_color": (1.0, 0.5)},
            {"bg_color": (1.2, 0.5, 0.5)},
            {"bg_color": (-0.1, 0.5, 0.5)},
            {"border_color": (0.1, 0.2, 1.5)},
            {"text_color": (True, 0.2, 0.3)},
            {"offset_x": float("nan")},
            {"offset_y": float("inf")},
            {"offset_x": True},
            {"bg_enabled": "yes"},
            {"bold": 1},
            {"italic": 0},
            {"align_with_line": "true"},
            {"show_leader": None},
            {"show_value": "false"},
        ],
    )
    def test_invalid_label_style_fields_rejected(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(InvalidInputError):
            LabelStyle(**kwargs)  # type: ignore[arg-type]


class TestSpecDefaultsAndEffectiveCaps:
    def test_measurement_spec_defaults_and_coercion(self) -> None:
        spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(10, 10), Point2D(110, 10)),
        )
        assert spec.label_style == LabelStyle()
        assert spec.end_cap is LineEndStyle.BUTT

        coerced = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(10, 10), Point2D(110, 10)),
            end_cap="tick",  # type: ignore[arg-type]
        )
        assert coerced.end_cap is LineEndStyle.TICK

        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(10, 10), Point2D(110, 10)),
                end_cap="invalid_cap",  # type: ignore[arg-type]
            )
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(10, 10), Point2D(110, 10)),
                label_style="not_a_style",  # type: ignore[arg-type]
            )

    def test_annotation_spec_defaults_and_effective_line_caps(self) -> None:
        arrow_default = AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.ARROW,
            points=(Point2D(10, 20), Point2D(100, 20)),
        )
        assert arrow_default.label_style == LabelStyle()
        assert arrow_default.line_start_cap is LineEndStyle.NONE
        assert arrow_default.line_end_cap is None
        assert effective_line_caps(arrow_default) == (
            LineEndStyle.NONE,
            LineEndStyle.CLOSED_ARROW,
        )
        assert arrow_default.effective_line_caps() == (
            LineEndStyle.NONE,
            LineEndStyle.CLOSED_ARROW,
        )

        arrow_explicit_none = AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.ARROW,
            points=(Point2D(10, 20), Point2D(100, 20)),
            line_start_cap="tick",  # type: ignore[arg-type]
            line_end_cap="none",  # type: ignore[arg-type]
        )
        assert effective_line_caps(arrow_explicit_none) == (
            LineEndStyle.TICK,
            LineEndStyle.NONE,
        )

        line_default = AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(10, 20), Point2D(100, 20)),
        )
        assert effective_line_caps(line_default) == (LineEndStyle.NONE, LineEndStyle.NONE)

        poly_custom = AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.POLYLINE,
            points=(Point2D(10, 20), Point2D(60, 40), Point2D(120, 20)),
            line_start_cap=LineEndStyle.DOT,
            line_end_cap=LineEndStyle.DIAMOND,
        )
        assert effective_line_caps(poly_custom) == (LineEndStyle.DOT, LineEndStyle.DIAMOND)

        with pytest.raises(InvalidInputError):
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(0, 0), Point2D(50, 0)),
                line_start_cap="bogus",  # type: ignore[arg-type]
            )
        with pytest.raises(InvalidInputError):
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(0, 0), Point2D(50, 0)),
                line_end_cap="bogus",  # type: ignore[arg-type]
            )
        with pytest.raises(InvalidInputError):
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(0, 0), Point2D(50, 0)),
                label_style={},  # type: ignore[arg-type]
            )


class TestMeasurementPdfExport:
    def test_all_label_shapes_and_border_styles_render_and_flatten(self, tmp_path: Path) -> None:
        src = _create_blank_pdf(tmp_path / "base.pdf", width=600, height=760)
        orig_bytes = src.read_bytes()
        out = tmp_path / "styled_m.pdf"
        flat_vec = tmp_path / "styled_m_vec.pdf"
        flat_ras = tmp_path / "styled_m_ras.pdf"
        cal = ScaleCalibration.from_ratio(50)

        border_cycle = list(LabelBorderStyle)
        specs = []
        for idx, shape in enumerate(LabelShape):
            y = 65.0 + idx * 95.0
            bstyle = border_cycle[idx % len(border_cycle)]
            specs.append(
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=(Point2D(60.0, y), Point2D(360.0, y)),
                    unit=MeasureUnit.M,
                    calibration=cal,
                    color=(0.15, 0.35, 0.75),
                    comment=f"Ściana {shape.value} ąćęłńóśźż",
                    label_style=LabelStyle(
                        shape=shape,
                        border_style=bstyle,
                        border_width=1.4,
                        bg_color=(0.95, 0.98, 1.0),
                        bg_opacity=0.88,
                        opacity=0.9,
                        italic=(idx % 2 == 1),
                    ),
                )
            )

        res = apply_measurements(src, out, specs)
        assert res.status is OperationStatus.SUCCESS
        assert res.metrics["measurements_applied"] == len(LabelShape)
        assert res.metrics["annotations_added"] == len(LabelShape) * 2
        assert src.read_bytes() == orig_bytes

        with pymupdf.open(out) as doc:
            page_text = doc[0].get_text()
            assert "Ściana" in page_text
            assert "ąćęłńóśźż" in page_text
            annots = list(doc[0].annots() or [])
            assert len(annots) == len(LabelShape) * 2

        res_vec = flatten_pdf(out, flat_vec, FlattenConfig(mode=FlattenMode.VECTOR))
        assert res_vec.metrics["annotations_after"] == 0
        diff_vec = int(
            np.count_nonzero(np.any(_render_clip_rgb(flat_vec) != 255, axis=2))
        )
        assert diff_vec > 2500

        res_ras = flatten_pdf(
            out, flat_ras, FlattenConfig(mode=FlattenMode.RASTER, raster_dpi=96)
        )
        assert res_ras.metrics["annotations_after"] == 0

    @pytest.mark.parametrize(
        ("cap", "expected_pdf_le"),
        [
            (LineEndStyle.NONE, pymupdf.PDF_ANNOT_LE_NONE),
            (LineEndStyle.BUTT, pymupdf.PDF_ANNOT_LE_BUTT),
            (LineEndStyle.CLOSED_ARROW, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW),
            (LineEndStyle.OPEN_ARROW, pymupdf.PDF_ANNOT_LE_OPEN_ARROW),
            (LineEndStyle.TICK, pymupdf.PDF_ANNOT_LE_SLASH),
            (LineEndStyle.DOT, pymupdf.PDF_ANNOT_LE_CIRCLE),
            (LineEndStyle.DIAMOND, pymupdf.PDF_ANNOT_LE_DIAMOND),
        ],
    )
    def test_distance_and_polyline_end_caps(
        self,
        tmp_path: Path,
        cap: LineEndStyle,
        expected_pdf_le: int,
    ) -> None:
        src = _create_blank_pdf(tmp_path / f"cap_src_{cap.value}.pdf", width=360, height=220)
        out = tmp_path / f"cap_out_{cap.value}.pdf"
        specs = [
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50, 70), Point2D(280, 70)),
                end_cap=cap,
                line_width=2.0,
            ),
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(50, 160), Point2D(160, 130), Point2D(280, 165)),
                end_cap=cap,
                line_width=2.0,
            ),
        ]
        res = apply_measurements(src, out, specs)
        assert res.status is OperationStatus.SUCCESS

        with pymupdf.open(out) as doc:
            page = doc[0]
            line_annots = [a for a in (page.annots() or []) if a.type[1] == "Line"]
            assert len(line_annots) == 1
            assert line_annots[0].line_ends == (expected_pdf_le, expected_pdf_le)

        # Verify polyline tip renders extra pixels when cap is not NONE.
        tip_arr = _render_clip_rgb(out, clip=(268, 152, 294, 178))
        non_white = int(np.count_nonzero(np.any(tip_arr != 255, axis=2)))
        if cap is not LineEndStyle.NONE:
            assert non_white > 40

    def test_show_value_false_with_and_without_comment(self, tmp_path: Path) -> None:
        src = _create_blank_pdf(tmp_path / "sv_src.pdf")
        out_comment_only = tmp_path / "sv_comment.pdf"
        out_no_label = tmp_path / "sv_none.pdf"

        spec_comment = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(60, 150), Point2D(320, 150)),
            comment="Tylko opis",
            label_style=LabelStyle(show_value=False),
        )
        res1 = apply_measurements(src, out_comment_only, [spec_comment])
        assert res1.metrics["annotations_added"] == 2
        with pymupdf.open(out_comment_only) as doc:
            txt = doc[0].get_text()
            assert "Tylko opis" in txt
            assert " m" not in txt

        spec_empty = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(60, 150), Point2D(320, 150)),
            comment=None,
            label_style=LabelStyle(show_value=False),
        )
        res2 = apply_measurements(src, out_no_label, [spec_empty])
        assert res2.metrics["annotations_added"] == 1
        with pymupdf.open(out_no_label) as doc:
            assert doc[0].get_text().strip() == ""
            assert len(list(doc[0].annots() or [])) == 1

    def test_bg_disabled_opacity_leader_and_align_with_line(self, tmp_path: Path) -> None:
        # Prepare a page with a solid blue backdrop patch behind where the label lands.
        backdrop_pdf = tmp_path / "backdrop.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=300)
        page.draw_rect(pymupdf.Rect(100, 70, 300, 160), color=None, fill=(0.2, 0.5, 0.9))
        doc.save(backdrop_pdf)
        doc.close()

        out_bg_on = tmp_path / "bg_on.pdf"
        out_bg_off = tmp_path / "bg_off.pdf"
        base_pts = (Point2D(100, 150), Point2D(300, 150))

        apply_measurements(
            backdrop_pdf,
            out_bg_on,
            [
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=base_pts,
                    label_style=LabelStyle(
                        bg_enabled=True, bg_color=(1.0, 1.0, 0.94), bg_opacity=1.0
                    ),
                )
            ],
        )
        apply_measurements(
            backdrop_pdf,
            out_bg_off,
            [
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=base_pts,
                    label_style=LabelStyle(bg_enabled=False),
                )
            ],
        )
        # In the label area above midpoint (200, 150), bg_on covers the blue backdrop with cream,
        # while bg_off leaves the blue backdrop visible.
        clip_lbl = (175, 125, 225, 142)
        mean_on = _render_clip_rgb(out_bg_on, clip=clip_lbl).mean(axis=(0, 1))
        mean_off = _render_clip_rgb(out_bg_off, clip=clip_lbl).mean(axis=(0, 1))
        assert mean_on[0] > mean_off[0] + 80.0  # Cream has much higher red than blue backdrop

        # Leader line check: displaced > 18 pt with show_leader=True vs False.
        blank = _create_blank_pdf(tmp_path / "leader_base.pdf", width=400, height=300)
        out_leader_on = tmp_path / "leader_on.pdf"
        out_leader_off = tmp_path / "leader_off.pdf"
        for target, show_leader in ((out_leader_on, True), (out_leader_off, False)):
            apply_measurements(
                blank,
                target,
                [
                    MeasurementSpec(
                        page_number=1,
                        kind=MeasurementKind.DISTANCE,
                        points=(Point2D(80, 200), Point2D(240, 200)),
                        label_style=LabelStyle(
                            offset_x=90.0,
                            offset_y=-70.0,
                            show_leader=show_leader,
                        ),
                    )
                ],
            )
        # Mid-region strictly between anchor (160, 200) and displaced box around (250, 115).
        mid_clip = (175, 155, 225, 190)
        nw_on = int(
            np.count_nonzero(np.any(_render_clip_rgb(out_leader_on, clip=mid_clip) != 255, axis=2))
        )
        nw_off = int(
            np.count_nonzero(
                np.any(_render_clip_rgb(out_leader_off, clip=mid_clip) != 255, axis=2)
            )
        )
        assert nw_on > 20
        assert nw_off == 0

        # Align-with-line rotation vs horizontal produces distinct visual output.
        out_horiz = tmp_path / "horiz.pdf"
        out_rot = tmp_path / "rot.pdf"
        sloped = (Point2D(60, 80), Point2D(320, 220))
        apply_measurements(
            blank,
            out_horiz,
            [
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=sloped,
                    comment="Dach",
                    label_style=LabelStyle(align_with_line=False),
                )
            ],
        )
        apply_measurements(
            blank,
            out_rot,
            [
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=sloped,
                    comment="Dach",
                    label_style=LabelStyle(align_with_line=True),
                )
            ],
        )
        arr_h = _render_clip_rgb(out_horiz, dpi=100)
        arr_r = _render_clip_rgb(out_rot, dpi=100)
        assert int(np.count_nonzero(np.any(arr_h != arr_r, axis=2))) > 200


class TestAnnotationCapsAndCaptionsPdfExport:
    def test_line_arrow_polyline_caps_and_styled_captions(self, tmp_path: Path) -> None:
        src = _create_blank_pdf(tmp_path / "ann_src.pdf", width=500, height=400)
        out = tmp_path / "ann_out.pdf"
        out_no_text = tmp_path / "ann_no_text.pdf"
        flat = tmp_path / "ann_flat.pdf"

        specs = [
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(50, 80), Point2D(280, 80)),
                color=(0.1, 0.45, 0.75),
                line_width=2.0,
                line_style=LineStyle.DASHED,
                line_start_cap=LineEndStyle.DOT,
                line_end_cap=LineEndStyle.DIAMOND,
                text="Oś główna ąćęłńóśźż",
                label_style=LabelStyle(
                    shape=LabelShape.PILL,
                    border_style=LabelBorderStyle.DOUBLE,
                    bg_color=(0.94, 0.99, 1.0),
                ),
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ARROW,
                points=(Point2D(50, 180), Point2D(310, 235)),
                color=(0.8, 0.15, 0.15),
                line_width=2.0,
                line_start_cap=LineEndStyle.TICK,
                text="Kierunek spadku",
                label_style=LabelStyle(
                    shape=LabelShape.ROUNDED,
                    align_with_line=True,
                    border_style=LabelBorderStyle.DASHED,
                ),
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.POLYLINE,
                points=(Point2D(50, 320), Point2D(180, 285), Point2D(320, 330)),
                color=(0.2, 0.55, 0.2),
                line_width=2.0,
                line_start_cap=LineEndStyle.OPEN_ARROW,
                line_end_cap=LineEndStyle.CLOSED_ARROW,
                text="Trasa kablowa",
                label_style=LabelStyle(
                    shape=LabelShape.BUBBLE,
                    offset_x=60.0,
                    offset_y=-30.0,
                    show_leader=True,
                ),
            ),
        ]

        res = apply_annotations(src, out, specs)
        assert res.status is OperationStatus.SUCCESS
        assert res.metrics["annotations_applied"] == 3

        with pymupdf.open(out) as doc:
            page = doc[0]
            annots = list(page.annots() or [])
            assert len(annots) == 3
            line_annots = [a for a in annots if a.type[1] == "Line"]
            assert len(line_annots) == 2
            assert line_annots[0].line_ends == (
                pymupdf.PDF_ANNOT_LE_CIRCLE,
                pymupdf.PDF_ANNOT_LE_DIAMOND,
            )
            assert line_annots[1].line_ends == (
                pymupdf.PDF_ANNOT_LE_SLASH,
                pymupdf.PDF_ANNOT_LE_CLOSED_ARROW,
            )
            text = page.get_text()
            assert "Oś główna ąćęłńóśźż" in text
            assert "Kierunek spadku" in text
            assert "Trasa kablowa" in text

        # Whitespace-only text must not render any caption text.
        apply_annotations(
            src,
            out_no_text,
            [
                AnnotationSpec(
                    page_number=1,
                    kind=AnnotationKind.LINE,
                    points=(Point2D(50, 80), Point2D(280, 80)),
                    text="   ",
                )
            ],
        )
        with pymupdf.open(out_no_text) as doc:
            assert doc[0].get_text().strip() == ""

        # Vector flattening removes all annotations while keeping vector captions and caps.
        res_flat = flatten_pdf(out, flat, FlattenConfig(mode=FlattenMode.VECTOR))
        assert res_flat.metrics["annotations_after"] == 0
        with pymupdf.open(flat) as doc:
            assert "Oś główna ąćęłńóśźż" in doc[0].get_text()

    def test_styled_text_and_callout_shapes(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "tc_src.pdf", num_pages=1)
        out = tmp_path / "tc_out.pdf"
        specs = [
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=50,
                y=60,
                width=160,
                height=44,
                text="Hex note",
                label_style=LabelStyle(
                    shape=LabelShape.HEXAGON,
                    border_style=LabelBorderStyle.DOUBLE,
                ),
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.CALLOUT,
                x=250,
                y=60,
                width=160,
                height=44,
                text="Pill callout",
                anchor=Point2D(210, 140),
                label_style=LabelStyle(
                    shape=LabelShape.PILL,
                    border_style=LabelBorderStyle.DASHED,
                ),
            ),
        ]
        res = apply_annotations(src, out, specs)
        assert res.status is OperationStatus.SUCCESS
        assert res.metrics["annotations_applied"] == 2
        with pymupdf.open(out) as doc:
            # TEXT (1) + CALLOUT (1) + CALLOUT leader (1) = 3 annotations
            assert len(list(doc[0].annots() or [])) == 3

    def test_rect_solid_text_custom_border_color_and_no_bg_export(self, tmp_path: Path) -> None:
        # Verify RECT+SOLID TEXT honors custom red border_color on black text and bg_enabled=False.
        backdrop = tmp_path / "rect_backdrop.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=420, height=220)
        page.draw_rect(pymupdf.Rect(220, 40, 380, 140), color=None, fill=(0.2, 0.55, 0.9))
        doc.save(backdrop)
        doc.close()

        out = tmp_path / "rect_custom_out.pdf"
        specs = [
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=40,
                y=50,
                width=140,
                height=50,
                text="Black text",
                color=(0.0, 0.0, 0.0),
                line_width=2.5,
                label_style=LabelStyle(
                    shape=LabelShape.RECT,
                    border_style=LabelBorderStyle.SOLID,
                    border_color=(0.95, 0.05, 0.05),
                ),
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=230,
                y=50,
                width=140,
                height=50,
                text="No bg",
                color=(0.0, 0.0, 0.0),
                bg_opacity=0.9,
                line_width=1.5,
                label_style=LabelStyle(
                    shape=LabelShape.RECT,
                    border_style=LabelBorderStyle.SOLID,
                    bg_enabled=False,
                ),
            ),
        ]
        res = apply_annotations(backdrop, out, specs)
        assert res.status is OperationStatus.SUCCESS

        # Top border of first TEXT box must render strongly red pixels (not black spec.color).
        top_border = _render_clip_rgb(out, clip=(50, 48, 170, 53))
        red_pixels = int(
            np.count_nonzero(
                (top_border[:, :, 0] > 180)
                & (top_border[:, :, 1] < 80)
                & (top_border[:, :, 2] < 80)
            )
        )
        assert red_pixels > 40

        # Lower interior of second TEXT box (bg_enabled=False) must show the blue backdrop through.
        interior = _render_clip_rgb(out, clip=(280, 78, 355, 95))
        mean_rgb = interior.mean(axis=(0, 1))
        assert mean_rgb[2] > mean_rgb[0] + 100.0

    def test_bubble_tail_aims_toward_anchor_when_offset(self, tmp_path: Path) -> None:
        src = _create_blank_pdf(tmp_path / "bubble_src.pdf", width=460, height=260)
        out_right = tmp_path / "bubble_right.pdf"
        out_left = tmp_path / "bubble_left.pdf"

        # Anchor at (200, 180). Displace box right (+90, -50) -> tail should shift toward left edge.
        apply_measurements(
            src,
            out_right,
            [
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=(Point2D(120, 180), Point2D(280, 180)),
                    comment="Bubble offset right",
                    label_style=LabelStyle(
                        shape=LabelShape.BUBBLE,
                        offset_x=90.0,
                        offset_y=-50.0,
                        show_leader=False,
                    ),
                )
            ],
        )
        # Displace box left (-90, -50) -> tail should shift toward right edge.
        apply_measurements(
            src,
            out_left,
            [
                MeasurementSpec(
                    page_number=1,
                    kind=MeasurementKind.DISTANCE,
                    points=(Point2D(120, 180), Point2D(280, 180)),
                    comment="Bubble offset left",
                    label_style=LabelStyle(
                        shape=LabelShape.BUBBLE,
                        offset_x=-90.0,
                        offset_y=-50.0,
                        show_leader=False,
                    ),
                )
            ],
        )

        # Box bottom edge is at y1 = anchor_y - 6.0 + offset_y = 124.0; tail protrudes to y=130.0.
        # For offset_x=+90, box center is x=290 (~[232, 348]); tail must aim left, not center.
        left_zone = _render_clip_rgb(out_right, clip=(230, 125, 270, 132))
        center_zone = _render_clip_rgb(out_right, clip=(282, 125, 298, 132))
        assert int(np.count_nonzero(np.any(left_zone != 255, axis=2))) > 15
        assert int(np.count_nonzero(np.any(center_zone != 255, axis=2))) == 0

        # For offset_x=-90, box center is x=110 (~[52, 168]); tail must aim right, not center.
        right_zone = _render_clip_rgb(out_left, clip=(130, 125, 170, 132))
        center_zone_l = _render_clip_rgb(out_left, clip=(102, 125, 118, 132))
        assert int(np.count_nonzero(np.any(right_zone != 255, axis=2))) > 15
        assert int(np.count_nonzero(np.any(center_zone_l != 255, axis=2))) == 0
