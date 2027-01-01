"""Tests for v0.3.0-m17: rich LabelStyle editor, end caps, live line length, Copy/Paste Style."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QScrollArea,
    QSpinBox,
    QWidget,
)

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    LineEndStyle,
    LineStyle,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    evaluate_measurement,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.preferences import ThemeMode
from pedro_editor.ui.theme import FocusOnlyWheelFilter
from pedro_editor.ui.viewer import PdfViewerTab
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_measurement_label_style_editor_all_controls_and_reset_position(
    qapp: QApplication, tmp_path: Path
) -> None:
    """All LabelStyle controls, end caps, color reset, and Reset position Undo/Redo work."""
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "meas_style.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        cal = ScaleCalibration.from_ratio(50.0)
        tab.set_default_file_scale(cal, update_existing=True)

        m_dist = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80.0, 120.0), Point2D(363.46, 120.0)),
                unit=MeasureUnit.M,
                calibration=cal,
                label_style=LabelStyle(offset_x=42.0, offset_y=-28.0),
            )
        )
        m_area = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.AREA,
                points=(Point2D(80.0, 220.0), Point2D(220.0, 220.0), Point2D(220.0, 340.0)),
                unit=MeasureUnit.M,
                calibration=cal,
            )
        )

        # Edit DISTANCE measurement
        tab.edit_element("measurement", m_dist)
        grp = tab._meas_label_style_group
        assert grp.isHidden() is False
        assert grp.show_value_cb.isHidden() is False
        assert tab._meas_end_cap_combo.isHidden() is False
        assert grp.shape_combo.count() == len(LabelShape)
        assert grp.border_style_combo.count() == len(LabelBorderStyle)
        assert tab._meas_end_cap_combo.count() == len(LineEndStyle)

        # End cap change -> architectural tick
        tab._meas_end_cap_combo.setCurrentIndex(
            tab._meas_end_cap_combo.findData(LineEndStyle.TICK)
        )
        assert tab.session.get_measurement(m_dist).spec.end_cap is LineEndStyle.TICK

        # Shape, opacity, background off/on, bg color & opacity
        grp.shape_combo.setCurrentIndex(grp.shape_combo.findData(LabelShape.BUBBLE))
        grp.opacity_spin.setValue(80)
        grp.bg_cb.setChecked(False)
        assert grp.bg_color_btn.isEnabled() is False
        assert grp.bg_opacity_spin.isEnabled() is False
        assert grp.bg_color_btn.text() == tr("viewer_label_no_bg", "pl")
        assert tab.session.get_measurement(m_dist).spec.label_style.bg_enabled is False

        grp.set_bg_color((0.92, 0.96, 1.0))
        assert grp.bg_cb.isChecked() is True
        assert grp.bg_color_btn.isEnabled() is True
        grp.bg_opacity_spin.setValue(70)

        # Border style NONE disables width/color; DASHED re-enables them
        grp.border_style_combo.setCurrentIndex(
            grp.border_style_combo.findData(LabelBorderStyle.NONE)
        )
        assert grp.border_width_spin.isEnabled() is False
        assert grp.border_color_btn.isEnabled() is False

        grp.border_style_combo.setCurrentIndex(
            grp.border_style_combo.findData(LabelBorderStyle.DASHED)
        )
        assert grp.border_width_spin.isEnabled() is True
        grp.border_width_spin.setValue(2.5)
        grp.set_border_color((0.05, 0.45, 0.35))
        assert grp.border_color_reset_btn.isEnabled() is True
        assert tab.session.get_measurement(m_dist).spec.label_style.border_color == pytest.approx(
            (0.05, 0.45, 0.35)
        )

        # Quick reset border color back to line color (None)
        grp.border_color_reset_btn.click()
        assert tab.session.get_measurement(m_dist).spec.label_style.border_color is None
        assert grp.border_color_btn.text() == tr("viewer_label_color_auto", "pl")

        # Text color + reset, font size, bold/italic, align, leader, show_value
        grp.set_text_color((0.1, 0.1, 0.6))
        assert tab.session.get_measurement(m_dist).spec.label_style.text_color == pytest.approx(
            (0.1, 0.1, 0.6)
        )
        grp.text_color_reset_btn.click()
        assert tab.session.get_measurement(m_dist).spec.label_style.text_color is None

        grp.font_size_spin.setValue(13.5)
        grp.bold_btn.setChecked(False)
        grp.italic_btn.setChecked(True)
        grp.align_cb.setChecked(True)
        grp.leader_cb.setChecked(False)
        grp.show_value_cb.setChecked(False)

        ls = tab.session.get_measurement(m_dist).spec.label_style
        assert ls.shape is LabelShape.BUBBLE
        assert ls.opacity == pytest.approx(0.80)
        assert ls.bg_enabled is True
        assert ls.bg_color == pytest.approx((0.92, 0.96, 1.0))
        assert ls.bg_opacity == pytest.approx(0.70)
        assert ls.border_style is LabelBorderStyle.DASHED
        assert ls.border_width == pytest.approx(2.5)
        assert ls.font_size == pytest.approx(13.5)
        assert ls.bold is False
        assert ls.italic is True
        assert ls.align_with_line is True
        assert ls.show_leader is False
        assert ls.show_value is False
        # Existing offset must stay intact during style edits
        assert ls.offset_x == pytest.approx(42.0)
        assert ls.offset_y == pytest.approx(-28.0)

        # Reset position button resets offset in 1 Undo step
        grp.reset_pos_btn.click()
        ls_reset = tab.session.get_measurement(m_dist).spec.label_style
        assert ls_reset.offset_x == pytest.approx(0.0)
        assert ls_reset.offset_y == pytest.approx(0.0)

        tab.undo_stack.undo()
        ls_undone = tab.session.get_measurement(m_dist).spec.label_style
        assert ls_undone.offset_x == pytest.approx(42.0)
        assert ls_undone.offset_y == pytest.approx(-28.0)

        tab.undo_stack.redo()
        ls_redone = tab.session.get_measurement(m_dist).spec.label_style
        assert ls_redone.offset_x == pytest.approx(0.0)
        assert ls_redone.offset_y == pytest.approx(0.0)

        # AREA measurement hides end-cap combo, keeps full LabelStyle editor visible
        tab.edit_element("measurement", m_area)
        assert tab._meas_end_cap_combo.isHidden() is True
        assert tab._meas_label_style_group.isHidden() is False
    finally:
        tab.close_document()
        tab.close()


def test_line_arrow_polyline_caption_caps_label_style_and_live_length(
    qapp: QApplication, tmp_path: Path
) -> None:
    """LINE/ARROW/POLYLINE expose live captions, start/end caps, LabelStyle, and live length."""
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "line_tools.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        cal_50 = ScaleCalibration.from_ratio(50.0)
        tab.set_default_file_scale(cal_50, update_existing=True)
        tab.set_unit(MeasureUnit.M)

        # 283.4646 pt = 100 mm on sheet -> 5.00 m at 1:50
        pts_line = (Point2D(100.0, 100.0), Point2D(383.4646, 100.0))
        a_line = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=pts_line,
                color=(0.12, 0.35, 0.85),
                label_style=LabelStyle(offset_x=25.0, offset_y=-30.0),
            )
        )
        a_arrow = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ARROW,
                points=(Point2D(100.0, 200.0), Point2D(300.0, 200.0)),
            )
        )
        a_poly = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.POLYLINE,
                points=(
                    Point2D(100.0, 300.0),
                    Point2D(241.7323, 300.0),
                    Point2D(241.7323, 441.7323),
                ),
            )
        )

        # 1. LINE: caption visible, caps default NONE/NONE, live calibrated length = 5.00 m (1:50)
        tab.edit_element("annotation", a_line)
        assert tab._annot_text_edit.isHidden() is False
        assert tab._annot_start_cap_combo.isHidden() is False
        assert tab._annot_end_cap_combo.isHidden() is False
        assert tab._annot_length_value_lbl.isHidden() is False
        assert tab._annot_label_style_group.isHidden() is False
        assert tab._annot_label_style_group.show_value_cb.isHidden() is True
        assert tab._annot_start_cap_combo.currentData() == LineEndStyle.NONE
        assert tab._annot_end_cap_combo.currentData() == LineEndStyle.NONE
        assert "5.00 m" in tab._annot_length_value_lbl.text()
        assert "1:50" in tab._annot_length_value_lbl.text()

        # Live caption editing
        tab._annot_text_edit.setText("Oś główna A-A")
        assert tab.session.get_annotation(a_line).spec.text == "Oś główna A-A"

        # Start/End caps editing
        tab._annot_start_cap_combo.setCurrentIndex(
            tab._annot_start_cap_combo.findData(LineEndStyle.DOT)
        )
        tab._annot_end_cap_combo.setCurrentIndex(
            tab._annot_end_cap_combo.findData(LineEndStyle.DIAMOND)
        )
        spec_line = tab.session.get_annotation(a_line).spec
        assert spec_line.line_start_cap is LineEndStyle.DOT
        assert spec_line.line_end_cap is LineEndStyle.DIAMOND

        # LabelStyle editing on line caption
        tab._annot_label_style_group.shape_combo.setCurrentIndex(
            tab._annot_label_style_group.shape_combo.findData(LabelShape.PILL)
        )
        tab._annot_label_style_group.align_cb.setChecked(True)
        spec_line2 = tab.session.get_annotation(a_line).spec
        assert spec_line2.label_style.shape is LabelShape.PILL
        assert spec_line2.label_style.align_with_line is True

        # Reset position on line caption + Undo
        tab._annot_label_style_group.reset_pos_btn.click()
        assert tab.session.get_annotation(a_line).spec.label_style.offset_x == pytest.approx(0.0)
        tab.undo_stack.undo()
        assert tab.session.get_annotation(a_line).spec.label_style.offset_x == pytest.approx(25.0)

        # Changing document scale/unit updates live calibrated length readout immediately
        tab.edit_element("annotation", a_line)
        tab.set_default_file_scale(ScaleCalibration.from_ratio(100.0), update_existing=True)
        assert "10.00 m" in tab._annot_length_value_lbl.text()
        assert "1:100" in tab._annot_length_value_lbl.text()
        tab.set_unit(MeasureUnit.CM)
        assert "1000.00 cm" in tab._annot_length_value_lbl.text()

        # 2. ARROW: effective default caps are NONE / CLOSED_ARROW
        tab.edit_element("annotation", a_arrow)
        assert tab._annot_start_cap_combo.currentData() == LineEndStyle.NONE
        assert tab._annot_end_cap_combo.currentData() == LineEndStyle.CLOSED_ARROW

        # 3. POLYLINE: calibrated length equals sum of both segments
        tab.set_unit(MeasureUnit.M)
        tab.set_default_file_scale(cal_50, update_existing=True)
        tab.edit_element("annotation", a_poly)
        expected = evaluate_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=tab.session.get_annotation(a_poly).spec.points,
                unit=MeasureUnit.M,
                calibration=cal_50,
            )
        )
        assert expected.formatted in tab._annot_length_value_lbl.text()
    finally:
        tab.close_document()
        tab.close()


def test_text_and_callout_box_shape_and_border_style_editor(
    qapp: QApplication, tmp_path: Path
) -> None:
    """TEXT and CALLOUT show compact Frame & Shape LabelStyle controls; RECT hides them."""
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "text_box_style.pdf", num_pages=1)
    tab = PdfViewerTab(lang="en")
    try:
        tab.open_document(pdf)
        a_text = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=60,
                y=60,
                width=180,
                height=48,
                text="Detail A",
            )
        )
        a_callout = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.CALLOUT,
                x=120,
                y=160,
                width=160,
                height=44,
                anchor=Point2D(60, 210),
                text="Callout note",
            )
        )
        a_rect = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=60,
                y=260,
                width=120,
                height=60,
            )
        )

        for uid in (a_text, a_callout):
            tab.edit_element("annotation", uid)
            grp = tab._annot_label_style_group
            assert grp.isHidden() is False
            assert grp.shape_combo.isHidden() is False
            assert grp.border_style_combo.isHidden() is False
            assert grp.border_width_spin.isHidden() is True
            assert grp.border_color_btn.isHidden() is False
            assert grp.opacity_spin.isHidden() is True
            assert grp.show_value_cb.isHidden() is True
            assert tab._annot_start_cap_combo.isHidden() is True
            assert tab._annot_length_value_lbl.isHidden() is True

            grp.shape_combo.setCurrentIndex(grp.shape_combo.findData(LabelShape.HEXAGON))
            grp.border_style_combo.setCurrentIndex(
                grp.border_style_combo.findData(LabelBorderStyle.DOUBLE)
            )
            grp.set_border_color((0.75, 0.12, 0.18))
            spec = tab.session.get_annotation(uid).spec
            assert spec.label_style.shape is LabelShape.HEXAGON
            assert spec.label_style.border_style is LabelBorderStyle.DOUBLE
            assert spec.label_style.border_color == pytest.approx((0.75, 0.12, 0.18))
            grp.border_color_reset_btn.click()
            assert tab.session.get_annotation(uid).spec.label_style.border_color is None

        tab.edit_element("annotation", a_rect)
        assert tab._annot_label_style_group.isHidden() is True
    finally:
        tab.close_document()
        tab.close()


def test_copy_paste_style_shortcuts_context_menu_and_single_undo(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Ctrl+Shift+C/V, PPM menu states/tooltips, multi-item paste, and single Undo step."""
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "copy_paste_style.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        cal = ScaleCalibration.from_ratio(50.0)
        tab.set_default_file_scale(cal, update_existing=True)

        # 1. Canvas keyboard hooks: Ctrl+Shift+C / Ctrl+Shift+V emit style signals ONLY
        sig_log: list[str] = []
        tab._canvas.copy_requested.connect(lambda: sig_log.append("copy"))
        tab._canvas.paste_requested.connect(lambda: sig_log.append("paste"))
        tab._canvas.copy_style_requested.connect(lambda: sig_log.append("copy_style"))
        tab._canvas.paste_style_requested.connect(lambda: sig_log.append("paste_style"))

        ev_c = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        ev_v = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        tab._canvas.keyPressEvent(ev_c)
        tab._canvas.keyPressEvent(ev_v)
        assert sig_log == ["copy_style", "paste_style"]

        # 2. Context menu when nothing selected -> both Copy Style & Paste Style disabled + tooltip
        empty_menu = tab._build_context_menu([])
        copy_act = next(
            a for a in empty_menu.actions() if tr("viewer_copy_style", "pl") in a.text()
        )
        paste_act = next(
            a for a in empty_menu.actions() if tr("viewer_paste_style", "pl") in a.text()
        )
        assert copy_act.isEnabled() is False
        assert paste_act.isEnabled() is False
        assert tr("disabled_reason_prefix", "pl") in copy_act.toolTip()
        assert tr("reason_no_copied_style", "pl") in paste_act.toolTip()

        # Create source measurement with rich style + multiple targets + locked target + stamp
        rich_ls = LabelStyle(
            shape=LabelShape.PILL,
            opacity=0.88,
            bg_enabled=True,
            bg_color=(0.90, 0.97, 0.93),
            bg_opacity=0.85,
            border_style=LabelBorderStyle.DASHED,
            border_width=2.0,
            border_color=(0.04, 0.50, 0.35),
            text_color=(0.03, 0.25, 0.18),
            font_size=12.0,
            bold=True,
            italic=True,
            align_with_line=True,
            offset_x=60.0,
            offset_y=-40.0,
            show_leader=True,
            show_value=True,
        )
        m_src = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80, 100), Point2D(320, 100)),
                unit=MeasureUnit.M,
                calibration=cal,
                color=(0.04, 0.55, 0.38),
                line_width=2.5,
                line_style=LineStyle.DASHED,
                opacity=0.9,
                end_cap=LineEndStyle.TICK,
                label_style=rich_ls,
            )
        )
        m_tgt = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(80, 220), Point2D(220, 220), Point2D(280, 280)),
                unit=MeasureUnit.M,
                calibration=cal,
                label_style=LabelStyle(offset_x=15.0, offset_y=22.0),
            )
        )
        a_tgt = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(80, 360), Point2D(300, 360)),
                text="Kabel zasilający",
                label_style=LabelStyle(offset_x=-10.0, offset_y=18.0),
            )
        )
        a_locked = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(80, 420), Point2D(300, 420)),
                color=(0.9, 0.1, 0.1),
                text="Zablokowana",
            )
        )
        tab.session.set_locked([("annotation", a_locked)], True)
        s_uid = tab.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(page_number=1, x=400, y=100, width=140, height=50),
            )
        )

        # Stamp-only selection disables Copy Style with clear tooltip
        stamp_menu = tab._build_context_menu([("stamp", s_uid)])
        stamp_copy_act = next(
            a for a in stamp_menu.actions() if tr("viewer_copy_style", "pl") in a.text()
        )
        assert stamp_copy_act.isEnabled() is False
        assert tr("reason_no_style_source", "pl") in stamp_copy_act.toolTip()

        # Copy style from m_src
        tab._canvas.select_overlay("measurement", m_src)
        assert tab.has_copied_style is False
        assert tab.copy_style_from_selected() is True
        assert tab.has_copied_style is True

        # Locked-only selection disables Paste Style with reason_locked
        locked_menu = tab._build_context_menu([("annotation", a_locked)])
        locked_paste = next(
            a for a in locked_menu.actions() if tr("viewer_paste_style", "pl") in a.text()
        )
        assert locked_paste.isEnabled() is False
        assert tr("reason_locked", "pl") in locked_paste.toolTip()

        # Paste style onto multiple targets (including 1 locked item) in ONE Undo step
        undo_idx_before = tab.undo_stack.index()
        tab._canvas.select_overlays(
            [("measurement", m_tgt), ("annotation", a_tgt), ("annotation", a_locked)]
        )
        applied = tab.paste_style_to_selected()
        assert applied == 2
        assert tab.undo_stack.index() == undo_idx_before + 1

        # Verify m_tgt received style while keeping its own manual offset (15, 22)
        m_after = tab.session.get_measurement(m_tgt).spec
        assert m_after.color == pytest.approx((0.04, 0.55, 0.38))
        assert m_after.line_width == pytest.approx(2.5)
        assert m_after.line_style is LineStyle.DASHED
        assert m_after.opacity == pytest.approx(0.9)
        assert m_after.end_cap is LineEndStyle.TICK
        assert m_after.label_style.shape is LabelShape.PILL
        assert m_after.label_style.border_style is LabelBorderStyle.DASHED
        assert m_after.label_style.align_with_line is True
        assert m_after.label_style.offset_x == pytest.approx(15.0)
        assert m_after.label_style.offset_y == pytest.approx(22.0)

        # Verify a_tgt received style + caps while keeping its own offset (-10, 18)
        a_after = tab.session.get_annotation(a_tgt).spec
        assert a_after.color == pytest.approx((0.04, 0.55, 0.38))
        assert a_after.line_width == pytest.approx(2.5)
        assert a_after.line_style is LineStyle.DASHED
        assert a_after.line_start_cap is LineEndStyle.TICK
        assert a_after.line_end_cap is LineEndStyle.TICK
        assert a_after.label_style.shape is LabelShape.PILL
        assert a_after.label_style.offset_x == pytest.approx(-10.0)
        assert a_after.label_style.offset_y == pytest.approx(18.0)

        # Locked item remained untouched
        assert tab.session.get_annotation(a_locked).spec.color == pytest.approx((0.9, 0.1, 0.1))

        # Single Undo reverts BOTH m_tgt and a_tgt at once!
        tab.undo_stack.undo()
        assert tab.session.get_measurement(m_tgt).spec.end_cap is LineEndStyle.BUTT
        assert tab.session.get_measurement(m_tgt).spec.label_style.shape is LabelShape.RECT
        assert tab.session.get_annotation(a_tgt).spec.line_end_cap is None
        assert tab.session.get_annotation(a_tgt).spec.label_style.shape is LabelShape.RECT

        # Single Redo reapplies BOTH!
        tab.undo_stack.redo()
        assert tab.session.get_measurement(m_tgt).spec.end_cap is LineEndStyle.TICK
        assert tab.session.get_annotation(a_tgt).spec.label_style.shape is LabelShape.PILL

        # Copying style from AREA/ANGLE must NOT clobber target LINE/ARROW/DISTANCE caps
        m_area = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.AREA,
                points=(Point2D(80, 500), Point2D(180, 500), Point2D(180, 580)),
                unit=MeasureUnit.M,
                calibration=cal,
                color=(0.35, 0.20, 0.78),
                label_style=LabelStyle(shape=LabelShape.HEXAGON),
            )
        )
        a_arrow_caps = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ARROW,
                points=(Point2D(240, 500), Point2D(420, 500)),
                line_start_cap=LineEndStyle.DOT,
                line_end_cap=LineEndStyle.DIAMOND,
            )
        )
        tab._canvas.select_overlay("measurement", m_area)
        assert tab.copy_style_from_selected() is True
        tab._canvas.select_overlays([("measurement", m_tgt), ("annotation", a_arrow_caps)])
        assert tab.paste_style_to_selected() == 2
        assert tab.session.get_measurement(m_tgt).spec.end_cap is LineEndStyle.TICK
        assert tab.session.get_measurement(m_tgt).spec.label_style.shape is LabelShape.HEXAGON
        assert tab.session.get_annotation(a_arrow_caps).spec.line_start_cap is LineEndStyle.DOT
        assert tab.session.get_annotation(a_arrow_caps).spec.line_end_cap is LineEndStyle.DIAMOND
        assert tab.session.get_annotation(a_arrow_caps).spec.color == pytest.approx(
            (0.35, 0.20, 0.78)
        )
    finally:
        tab.close_document()
        tab.close()


def test_properties_dock_fits_within_348px_dark_and_light_and_wheel_filter(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Properties dock fits within 348 px in Dark/Light & PL/EN and obeys FocusOnlyWheelFilter."""
    pdf = create_large_format_a0_pdf(tmp_path / "dock_fit.pdf")
    win = MainWindow(lang="pl")
    try:
        win.resize(1360, 860)
        win.show()
        qapp.processEvents()
        tab = win._viewer_tab
        tab.open_document(pdf)
        cal = ScaleCalibration.from_ratio(50.0)
        tab.set_default_file_scale(cal, update_existing=True)

        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80, 120), Point2D(320, 120)),
                unit=MeasureUnit.M,
                calibration=cal,
                comment="Komentarz pomiaru",
            )
        )
        a_line = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(80, 220), Point2D(320, 220)),
                text="Opis linii",
            )
        )
        a_text = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=80,
                y=300,
                width=180,
                height=50,
                text="Pole tekstowe",
            )
        )

        wheel_filter = FocusOnlyWheelFilter()
        wheel_ev = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPointF(0, 0).toPoint(),
            QPointF(0, 120).toPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )

        scroll = tab._properties_panel.findChild(QScrollArea)
        assert scroll is not None
        inner = scroll.widget()
        assert inner is not None

        for theme in (ThemeMode.DARK, ThemeMode.LIGHT):
            win.set_theme_mode(theme)
            for lang in ("pl", "en"):
                win.set_language(lang)
                for kind, uid in (
                    ("measurement", m_uid),
                    ("annotation", a_line),
                    ("annotation", a_text),
                ):
                    tab.edit_element(kind, uid)
                    tab._workspace.resizeDocks(
                        [tab._props_dock], [348], Qt.Orientation.Horizontal
                    )
                    qapp.processEvents()
                    assert scroll.horizontalScrollBarPolicy() == (
                        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                    )
                    assert scroll.widgetResizable() is True
                    # Check zero child clipping in our styled groups (real QPA also checks <= 348)
                    is_offscreen = qapp.platformName().lower() == "offscreen"
                    if not is_offscreen:
                        assert inner.minimumSizeHint().width() <= 348, (
                            f"Overflow in {theme.value}/{lang} for {kind}: "
                            f"minWidth={inner.minimumSizeHint().width()} > 348"
                        )
                    for grp in (
                        tab._meas_label_style_group,
                        tab._annot_label_style_group,
                    ):
                        if not grp.isHidden():
                            for ch in grp.findChildren(QWidget):
                                if not ch.isHidden() and ch.parentWidget() is grp:
                                    assert ch.geometry().right() <= grp.width(), (
                                        f"Clipped child {type(ch).__name__} in "
                                        f"{theme.value}/{lang}/{kind}"
                                    )

        # Verify all new combos and spinboxes obey FocusOnlyWheelFilter when unfocused
        for ctrl in (
            tab._meas_end_cap_combo,
            tab._meas_label_style_group.shape_combo,
            tab._meas_label_style_group.opacity_spin,
            tab._meas_label_style_group.bg_opacity_spin,
            tab._meas_label_style_group.border_style_combo,
            tab._meas_label_style_group.border_width_spin,
            tab._meas_label_style_group.font_size_spin,
            tab._annot_start_cap_combo,
            tab._annot_end_cap_combo,
            tab._annot_label_style_group.shape_combo,
        ):
            assert isinstance(ctrl, (QComboBox, QSpinBox, QDoubleSpinBox))
            assert ctrl.focusPolicy() == Qt.FocusPolicy.StrongFocus
            assert ctrl.hasFocus() is False
            assert wheel_filter.eventFilter(ctrl, wheel_ev) is True
    finally:
        win._proc_preview_pane.close_document()
        win._viewer_tab.close_all_documents()
        win.close()
