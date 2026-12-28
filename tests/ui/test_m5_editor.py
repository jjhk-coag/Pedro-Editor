"""Comprehensive UI & session tests for Milestone 5 editor features."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    BookmarkEntry,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationStatus,
    Point2D,
    RedactionBox,
    ScaleCalibration,
)
from pedro_editor.ui.viewer import PdfViewerTab
from pedro_editor.ui.viewer.transform_handles import (
    scale_points_in_rect,
    snap_point_to_angle_step,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_snap_point_to_angle_step_and_scale_points_in_rect() -> None:
    anchor = Point2D(0.0, 0.0)
    target = Point2D(100.0, 5.0)  # near 0 deg
    snapped_0 = snap_point_to_angle_step(anchor, target, ctrl_held=True, step_deg=30.0)
    assert snapped_0.y == pytest.approx(0.0, abs=1e-4)
    assert snapped_0.x == pytest.approx((100.0**2 + 5.0**2) ** 0.5, abs=1e-4)

    target_32 = Point2D(86.0, 53.0)  # near 30 deg
    snapped_30 = snap_point_to_angle_step(anchor, target_32, ctrl_held=True, step_deg=30.0)
    assert snapped_30.y / snapped_30.x == pytest.approx(3**0.5 / 3.0, abs=1e-3)

    # Disabled when ctrl_held=False
    assert snap_point_to_angle_step(anchor, target, ctrl_held=False) == target

    pts = (Point2D(10.0, 20.0), Point2D(110.0, 20.0), Point2D(110.0, 70.0))
    scaled = scale_points_in_rect(pts, (10.0, 20.0, 100.0, 50.0), (10.0, 20.0, 200.0, 100.0))
    assert scaled[0] == Point2D(10.0, 20.0)
    assert scaled[1] == Point2D(210.0, 20.0)
    assert scaled[2] == Point2D(210.0, 120.0)


def test_undo_redo_grouping_locking_zorder(qapp: QApplication, tmp_path: Path) -> None:
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "org.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)

        # Page rotate undo/redo
        tab.rotate_current_page(90)
        assert tab.session.pages[0].rotation_delta == 90
        tab.undo_stack.undo()
        assert tab.session.pages[0].rotation_delta == 0
        tab.undo_stack.redo()
        assert tab.session.pages[0].rotation_delta == 90

        # Add two annotations and group them
        a1 = tab.add_annotation(
            AnnotationSpec(
                page_number=1, kind=AnnotationKind.TEXT, x=50, y=50, width=100, height=40, text="A1"
            )
        )
        a2 = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.HIGHLIGHT,
                x=180,
                y=50,
                width=120,
                height=40,
                opacity=0.35,
            )
        )

        # Z-order reorder (a2 starts on top of a1)
        z1_before = tab._canvas._annotation_items[a1].zValue()
        z2_before = tab._canvas._annotation_items[a2].zValue()
        assert z2_before > z1_before

        tab._canvas.select_overlay("annotation", a1)
        tab.change_selected_z_order("front")
        assert (
            tab._canvas._annotation_items[a1].zValue()
            > tab._canvas._annotation_items[a2].zValue()
        )

        # Group both items and verify selecting one selects both
        tab._canvas._annotation_items[a1].setSelected(True)
        tab._canvas._annotation_items[a2].setSelected(True)
        tab.group_selected()
        meta1 = tab.session.get_overlay_meta("annotation", a1)
        meta2 = tab.session.get_overlay_meta("annotation", a2)
        assert meta1 is not None and meta2 is not None
        assert meta1[2] is not None and meta1[2] == meta2[2]

        tab._canvas.select_overlay("annotation", a1)
        assert tab._canvas._annotation_items[a2].isSelected() is True

        # Moving one grouped annotation translates its sibling by the same (dx, dy)
        a1_spec = tab.session.get_annotation(a1).spec
        a2_x_before = tab.session.get_annotation(a2).spec.x
        moved_a1 = AnnotationSpec(
            page_number=a1_spec.page_number,
            kind=a1_spec.kind,
            x=a1_spec.x + 30.0,
            y=a1_spec.y + 15.0,
            width=a1_spec.width,
            height=a1_spec.height,
            text=a1_spec.text,
        )
        tab._canvas.annotation_changed.emit(a1, moved_a1)
        assert tab.session.get_annotation(a2).spec.x == pytest.approx(a2_x_before + 30.0)

        # Lock blocks deletion
        tab.toggle_lock_selected()
        assert tab.session.is_locked("annotation", a1) is True
        tab._on_delete_selected_overlay()
        assert tab.session.get_annotation(a1) is not None

        # Unlock then delete
        tab.toggle_lock_selected()
        assert tab.session.is_locked("annotation", a1) is False
        tab.ungroup_selected()
        assert tab.session.get_overlay_meta("annotation", a1)[2] is None

        # Undo restores group
        tab.undo_stack.undo()
        assert tab.session.get_overlay_meta("annotation", a1)[2] is not None
    finally:
        tab.close_document()
        tab.close()


def test_independent_scale_and_default_scale_recalculation(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "ind_scale.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        cal_1_50 = ScaleCalibration.from_ratio(50.0)
        cal_1_100 = ScaleCalibration.from_ratio(100.0)
        tab.set_default_file_scale(cal_1_50, update_existing=True)

        m_linked = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50, 50), Point2D(150, 50)),
                unit=MeasureUnit.M,
                calibration=cal_1_50,
            ),
            uses_default_scale=True,
        )
        m_indep = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(50, 100), Point2D(150, 100), Point2D(150, 150)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(20.0),
            ),
            uses_default_scale=False,
        )

        # Changing default file scale recalculates linked, preserves independent
        tab.set_default_file_scale(cal_1_100, update_existing=True)
        assert tab.session.get_measurement(m_linked).spec.calibration.scale_ratio == pytest.approx(
            100.0
        )
        assert tab.session.get_measurement(m_indep).spec.calibration.scale_ratio == pytest.approx(
            20.0
        )
    finally:
        tab.close_document()
        tab.close()


def test_clipboard_paste_text_and_image_and_full_export(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = create_multipage_pdf(tmp_path / "paste.pdf", num_pages=2)
    out = tmp_path / "paste_out.pdf"
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)

        # Paste text
        clipboard = qapp.clipboard()
        clipboard.setText("Pasted note text")
        res_txt = tab.paste_from_clipboard()
        assert res_txt is not None and res_txt[0] == "annotation"
        assert len(tab.annotations) == 1

        # Paste image
        img = QImage(64, 32, QImage.Format.Format_RGBA8888)
        img.fill(0xFFFF0000)
        clipboard.setImage(img)
        res_img = tab.paste_from_clipboard()
        assert res_img is not None and res_img[0] == "stamp"
        assert len(tab.stamps) == 1

        # Add bookmark + redaction
        tab.session.set_bookmarks([BookmarkEntry(level=1, title="Start", page_number=1)])
        tab.add_redaction(
            RedactionBox(page_number=1, x=20, y=20, width=80, height=30, overlay_text="HIDDEN")
        )

        # Export non-destructive copy (unflattened: stamp + text annot stored as annotations)
        save_res = tab.save_annotated_copy(out, flatten=False)
        assert save_res.status is OperationStatus.SUCCESS
        assert out.is_file()
        with pymupdf.open(out) as doc:
            toc = doc.get_toc(simple=True)
            assert any("Start" in row[1] for row in toc)
            annots = list(doc[0].annots() or [])
            assert len(annots) >= 2
    finally:
        tab.close_document()
        tab.close()


def test_m55_dock_recovery_exact_length_visual_effects_typography_and_context_menu(
    qapp: QApplication, tmp_path: Path
) -> None:
    from pedro_editor.core import LineStyle, TextAlign, evaluate_measurement

    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "m55.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)

        # 1. Dock recovery from off-screen floating position
        tab.set_properties_visible(True)
        tab.props_dock.setFloating(True)
        qapp.processEvents()
        tab.props_dock.move(-9000, -9000)
        qapp.processEvents()
        tab.set_properties_visible(False)
        tab.set_properties_visible(True)
        assert tab.props_dock.isFloating() is False
        assert tab.props_dock.isHidden() is False

        tab.reset_dock_layout()
        assert tab.thumbs_dock.isFloating() is False
        assert tab.props_dock.isFloating() is False

        # 2. Focused Measurement Properties: 3 categories + exact length resize + Undo
        cal = ScaleCalibration.from_ratio(100.0)
        tab.set_default_file_scale(cal, update_existing=True)
        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50.0, 50.0), Point2D(150.0, 50.0)),
                unit=MeasureUnit.M,
                calibration=cal,
            )
        )
        tab.edit_element("measurement", m_uid)
        assert tab._scale_group.isHidden() is True
        assert tab._stamp_group.isHidden() is True
        assert tab._meas_cat_scale.isHidden() is False
        assert tab._meas_cat_length.isHidden() is False
        assert tab._meas_cat_visual.isHidden() is False

        tab._meas_exact_length_spin.setValue(25.0)
        tab._meas_apply_length_btn.click()
        resized = tab.session.get_measurement(m_uid).spec
        assert evaluate_measurement(resized).value_in_unit == pytest.approx(25.0, abs=1e-3)
        tab.undo_stack.undo()
        restored = tab.session.get_measurement(m_uid).spec
        assert evaluate_measurement(restored).value_in_unit != pytest.approx(25.0, abs=1e-2)

        # Visual effects (line style, opacity, color, comment)
        tab.edit_element("measurement", m_uid)
        idx_wavy = tab._meas_line_style_combo.findData(LineStyle.WAVY)
        tab._meas_line_style_combo.setCurrentIndex(idx_wavy)
        tab._meas_opacity_spin.setValue(60)
        tab._meas_comment_edit.setText("Sprawdzić osiowanie")
        tab._meas_comment_edit.textEdited.emit("Sprawdzić osiowanie")
        tab._apply_measurement_color((0.1, 0.2, 0.9))
        updated_m = tab.session.get_measurement(m_uid).spec
        assert updated_m.line_style is LineStyle.WAVY
        assert updated_m.opacity == pytest.approx(0.6)
        assert updated_m.comment == "Sprawdzić osiowanie"
        assert updated_m.color == pytest.approx((0.1, 0.2, 0.9))

        # 3. Focused Annotation typography
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=60,
                y=120,
                width=200,
                height=60,
                text="Opis",
            )
        )
        tab.edit_element("annotation", a_uid)
        assert tab._meas_edit_group.isHidden() is True
        assert tab._stamp_group.isHidden() is True
        tab._annot_font_family_combo.setCurrentIndex(
            tab._annot_font_family_combo.findData("Segoe UI")
        )
        tab._annot_bold_btn.setChecked(True)
        tab._annot_italic_btn.setChecked(True)
        tab._annot_underline_btn.setChecked(True)
        tab._annot_align_combo.setCurrentIndex(
            tab._annot_align_combo.findData(TextAlign.CENTER)
        )
        tab._annot_bg_opacity_spin.setValue(0)
        tab._apply_annotation_colors(color=(0.0, 0.0, 0.5), fill_color=(1.0, 1.0, 0.0))
        updated_a = tab.session.get_annotation(a_uid).spec
        assert updated_a.font_family == "Segoe UI"
        assert updated_a.bold is True
        assert updated_a.italic is True
        assert updated_a.underline is True
        assert updated_a.text_align is TextAlign.CENTER
        assert updated_a.bg_opacity == pytest.approx(0.0)
        assert updated_a.color == pytest.approx((0.0, 0.0, 0.5))

        # 4. RMB Context Menu structure
        menu = tab._build_context_menu([("measurement", m_uid), ("annotation", a_uid)])
        action_texts = [a.text() for a in menu.actions() if a.text()]
        assert len(action_texts) >= 6
        layer_actions = [a for a in menu.actions() if a.menu() is not None]
        assert len(layer_actions) == 1
        assert len(layer_actions[0].menu().actions()) == 4
    finally:
        tab.close_document()
        tab.close()


def test_eod_unit_switch_smart_dock_and_text_snap_highlighter(
    qapp: QApplication, tmp_path: Path
) -> None:
    from pedro_editor.ui.viewer.canvas import snap_highlight_rects_to_page_text

    _ = qapp
    # Create synthetic text PDF for Edge-style highlight snap test
    txt_pdf = tmp_path / "text_snap.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        page.insert_text((50, 80), "Hello Pedro PDF Editor", fontsize=14)
        doc.save(txt_pdf)

    with pymupdf.open(txt_pdf) as doc:
        rects = snap_highlight_rects_to_page_text(
            doc[0], Point2D(45.0, 68.0), Point2D(220.0, 86.0)
        )
        assert len(rects) == 1
        assert rects[0][2] > 80.0

    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(txt_pdf)

        # Smart dock minimum sizes prevent tiny collapsed box on first drop
        assert tab._properties_panel.minimumWidth() >= 260
        assert tab._properties_panel.minimumHeight() >= 220

        # Unit switch m -> cm -> mm updates global session + existing measurement + spinboxes
        cal = ScaleCalibration.from_ratio(100.0)
        tab.set_default_file_scale(cal, update_existing=True)
        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50.0, 150.0), Point2D(150.0, 150.0)),
                unit=MeasureUnit.M,
                calibration=cal,
            )
        )
        val_m = tab.session.get_measurement(m_uid).spec
        assert val_m.unit is MeasureUnit.M

        tab._unit_combo.setCurrentIndex(tab._unit_combo.findData(MeasureUnit.CM))
        assert tab.unit is MeasureUnit.CM
        assert tab.session.get_measurement(m_uid).spec.unit is MeasureUnit.CM

        tab.edit_element("measurement", m_uid)
        len_cm = tab._meas_exact_length_spin.value()
        tab._meas_unit_combo.setCurrentIndex(tab._meas_unit_combo.findData(MeasureUnit.MM))
        assert tab.session.get_measurement(m_uid).spec.unit is MeasureUnit.MM
        assert tab._meas_exact_length_spin.value() == pytest.approx(len_cm * 10.0, rel=1e-2)
        assert "mm" in tab._meas_exact_length_spin.suffix()

        # Freehand highlight defaults update cleanly from Properties panel
        h_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.HIGHLIGHT,
                points=(Point2D(40, 200), Point2D(120, 205), Point2D(200, 210)),
                line_width=14.0,
                fill_color=(1.0, 0.9, 0.2),
                opacity=0.35,
            )
        )
        tab.edit_element("annotation", h_uid)
        tab._annot_line_width_spin.setValue(24.0)
        assert tab._canvas._highlight_width == pytest.approx(24.0)
    finally:
        tab.close_document()
        tab.close()
