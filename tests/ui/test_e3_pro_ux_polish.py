"""Tests for v0.3.0-m8 pro UX polish: pixel brushes, wheel filter, dual colors, rich text."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QSpinBox

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
    apply_annotations,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.color_picker_widget import DualColorControl
from pedro_editor.ui.preferences import AppPreferences
from pedro_editor.ui.theme import FocusOnlyWheelFilter, build_stylesheet
from pedro_editor.ui.viewer import ViewerMode
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_spinbox_arrows_qss_and_focus_only_wheel_filter(qapp: QApplication) -> None:
    _ = qapp
    qss_light = build_stylesheet("light")
    assert "chevron_light_up.png" in qss_light
    assert "chevron_light_down.png" in qss_light
    assert "padding: 2px 20px 2px 6px;" in qss_light

    flt = FocusOnlyWheelFilter()
    sb = QSpinBox()
    sb.setRange(0, 100)
    sb.setValue(10)
    ev = QWheelEvent(
        QPointF(5, 5),
        QPointF(5, 5),
        QPointF(0, 0).toPoint(),
        QPointF(0, 120).toPoint(),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    # Without focus -> wheel MUST be blocked
    assert sb.hasFocus() is False
    assert flt.eventFilter(sb, ev) is True


def test_dual_color_control_and_recent_colors(qapp: QApplication, tmp_path: Path) -> None:
    _ = qapp
    qs = QSettings(str(tmp_path / "colors.ini"), QSettings.Format.IniFormat)
    prefs = AppPreferences(settings=qs)
    prefs.add_recent_color("#ff00aa")
    prefs.add_recent_color("#00aaff")
    recents = prefs.get_recent_colors()
    assert recents[0] == "#00AAFF"
    assert recents[1] == "#FF00AA"

    dc = DualColorControl(
        color1=(0.0, 0.0, 1.0),
        color2=(1.0, 0.0, 0.0),
        preferences=prefs,
        lang="pl",
    )
    emitted: list[object] = []
    dc.active_color_changed.connect(emitted.append)
    assert dc.active_slot == 0
    dc.switch_slot(1)
    assert dc.active_slot == 1
    assert dc.active_color == (1.0, 0.0, 0.0)
    assert len(emitted) == 1


def test_partial_rich_text_html_and_underline_color_export(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    src = create_multipage_pdf(tmp_path / "rich_src.pdf", num_pages=1)
    dst = tmp_path / "rich_out.pdf"
    spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.TEXT,
        x=40,
        y=60,
        width=240,
        height=60,
        text="Normal Bold Red",
        rich_html="<p>Normal <b>Bold</b> <span style='color:#DC2626'>Red</span></p>",
        underline=True,
        underline_color=(0.86, 0.15, 0.15),
    )
    res = apply_annotations(src, dst, [spec])
    assert res.status.value == "success"
    with pymupdf.open(dst) as doc:
        assert doc.page_count == 1


def test_m8_ui_polish_empty_props_objects_dock_group_drag_instant_undo(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf1 = create_multipage_pdf(tmp_path / "doc_a.pdf", num_pages=2)
    pdf2 = create_multipage_pdf(tmp_path / "doc_b.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        # 1) Bottom status/report container hidden while in editor
        assert win._status_container.isHidden() is True
        win.open_processing_standalone(1)
        assert win._status_container.isHidden() is False
        win._tabs.setCurrentIndex(0)
        assert win._status_container.isHidden() is True

        tab = win._viewer_tab
        # 2) Brush size suffix is px (pixels)
        assert tab._brush_size_spin.suffix().strip() == "px"

        # 3) Empty Properties state shows ONLY informative empty message
        tab._editing_target = None
        tab._update_edit_mode_ui()
        assert tab._props_empty_lbl.isHidden() is False
        assert tab._scale_group.isHidden() is True
        assert tab._stamp_group.isHidden() is True

        # 4) Context menu keeps unavailable actions visible & disabled with reason tooltip
        menu = tab._build_context_menu([])
        assert menu.toolTipsVisible() is True
        disabled_acts = [a for a in menu.actions() if not a.isSeparator() and not a.isEnabled()]
        assert len(disabled_acts) >= 4
        assert any("Niedostępne" in a.toolTip() for a in disabled_acts)

        # 5) Objects List dock strictly reflects active document tab
        tab.open_document(pdf1)
        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(30, 30), Point2D(120, 30)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(1.0),
            )
        )
        tab.set_objects_visible(True)
        assert tab._objects_list.count() == 1
        tab.open_document(pdf2)
        assert tab._objects_list.count() == 0
        tab.switch_document_tab(0)
        assert tab._objects_list.count() == 1

        # 6) Instant Undo/Redo reuses existing TiledPageItem without rebuild
        orig_page_item = tab._canvas.page_item
        assert orig_page_item is not None
        tab.undo_stack.undo()
        assert tab._canvas.page_item is orig_page_item
        tab.undo_stack.redo()
        assert tab._canvas.page_item is orig_page_item

        # 7) Real-time group drag preview moves sibling item's pos()
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=40,
                y=100,
                width=120,
                height=36,
                text="Grouped sibling",
            )
        )
        gid = tab.session.group_items([("measurement", m_uid), ("annotation", a_uid)])
        assert gid is not None
        tab._reload_current_page_overlays()
        sib_item = tab._canvas._annotation_items[a_uid]
        start_pos = QPointF(sib_item.pos())
        tab._canvas._preview_group_delta(gid, "measurement", m_uid, 35.0, 20.0)
        assert sib_item.pos().x() == pytest.approx(start_pos.x() + 35.0)
        assert sib_item.pos().y() == pytest.approx(start_pos.y() + 20.0)
        tab._canvas._clear_group_delta(gid)
        assert sib_item.pos() == start_pos

        # 8) Paint all 6 crisp distinct brushes without errors
        for mode in (
            ViewerMode.FINELINER,
            ViewerMode.PEN,
            ViewerMode.PENCIL,
            ViewerMode.MARKER,
            ViewerMode.BRUSH,
            ViewerMode.SPRAY,
        ):
            tab._canvas._paint_segment(Point2D(20, 40), Point2D(100, 55), mode)
        assert tab._canvas.export_paint_layer_png() is not None
    finally:
        win._proc_preview_pane.close_document()
        win._viewer_tab.close_all_documents()
        win.close()
