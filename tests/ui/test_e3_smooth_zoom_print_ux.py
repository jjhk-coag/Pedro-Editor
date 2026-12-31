"""Tests for v0.3.0-m7.5: smooth zoom, unified Ribbon, print preview, Detect-and-Copy."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionGraphicsItem

from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.print_dialog import PdfPrintDialog
from pedro_editor.ui.theme import (
    PROCESSING_TOOLTIP_DELAY_MS,
    TOOLTIP_WAKEUP_DELAY_MS,
    FastTooltipProxyStyle,
)
from pedro_editor.ui.viewer import ViewerMode
from pedro_editor.ui.viewer.canvas import select_tile_zoom_tier
from pedro_editor.ui.viewer.tile_cache import PdfTileCache
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_smooth_zoom_zero_lag_interactive_mode_and_mipmap_tiers(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    assert select_tile_zoom_tier(0.20) == 0.25
    assert select_tile_zoom_tier(0.95) == 1.0
    assert select_tile_zoom_tier(1.80) == 2.0
    assert select_tile_zoom_tier(7.50) == 8.0

    pdf = create_multipage_pdf(tmp_path / "zoom.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        canvas = tab._canvas
        page_item = canvas._page_item
        assert page_item is not None
        assert not page_item._base_pixmap.isNull()

        # Paint once in interactive zoom mode -> MUST trigger ZERO cache misses!
        cache: PdfTileCache = page_item._cache
        misses_before = cache.misses
        page_item.set_interactive_zooming(True)
        img = QImage(400, 400, QImage.Format.Format_ARGB32)
        painter = QPainter(img)
        opt = QStyleOptionGraphicsItem()
        opt.exposedRect = page_item.boundingRect()
        page_item.paint(painter, opt, None)
        painter.end()
        assert cache.misses == misses_before

        # Settling interactive mode renders crisp mipmap tiles cleanly
        page_item.set_interactive_zooming(False)
        painter = QPainter(img)
        page_item.paint(painter, opt, None)
        painter.end()
        assert page_item._last_crisp_tier is not None

        # Ctrl+Wheel sets smooth target zoom & enters interactive mode immediately
        start_z = canvas.zoom_factor
        we = QWheelEvent(
            QPointF(200, 200),
            QPointF(200, 200),
            QPointF(0, 0).toPoint(),
            QPointF(0, 120).toPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(we)
        assert canvas.zoom_factor > start_z
        assert page_item._interactive_zooming is True
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_ribbon_order_compact_groups_qat_and_processing_tooltip_500ms(
    qapp: QApplication,
) -> None:
    _ = qapp
    assert tr("ribbon_home", "pl") == "Główne"
    assert not get_icon("pan", dark=False, size=20).isNull()
    assert not get_icon("print", dark=False, size=20).isNull()

    win = MainWindow(lang="pl")
    try:
        assert win._ribbon.tabText(0) == "Główne"
        assert win._ribbon.tabText(1) == "Komentarze"
        assert win._ribbon.tabText(2) == "Pomiary"
        assert win._ribbon.tabText(3) == "Widok"
        assert win.minimumSizeHint().height() <= 600

        # QAT buttons have transparent qatButton property & include Print
        assert win._qat_open_btn.property("qatButton") is True
        assert win._qat_save_btn.property("qatButton") is True
        assert win._qat_print_btn.property("qatButton") is True
        assert win._qat_undo_btn.property("qatButton") is True
        assert win._qat_redo_btn.property("qatButton") is True

        # Compact Narzędzia group exists on all 4 tabs and stays in lockstep
        tab = win._viewer_tab
        assert len(tab._synced_mode_buttons[ViewerMode.PAN]) == 4
        assert len(tab._synced_mode_buttons[ViewerMode.SELECT]) == 4
        tab.set_mode(ViewerMode.PAN)
        assert all(b.isChecked() for b in tab._synced_mode_buttons[ViewerMode.PAN])
        assert all(not b.isChecked() for b in tab._synced_mode_buttons[ViewerMode.SELECT])

        # Compact Widok zoom combos exist on Główne, Komentarze, Pomiary
        assert len(tab._synced_zoom_combos) == 3

        # Tooltip delay: 500 ms on Processing buttons, 250 ms on regular widgets
        style = FastTooltipProxyStyle()
        assert (
            style.styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay, None, win._qat_open_btn)
            == TOOLTIP_WAKEUP_DELAY_MS
        )
        for pbtn in win._proc_tool_buttons.values():
            assert (
                style.styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay, None, pbtn)
                == PROCESSING_TOOLTIP_DELAY_MS
            )
            assert PROCESSING_TOOLTIP_DELAY_MS == 500
            assert "—" in pbtn.toolTip()
    finally:
        win.close()


def test_print_dialog_preview_and_detect_copy_native_pdf(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = tmp_path / "print_copy.pdf"
    with pymupdf.open() as doc:
        p1 = doc.new_page(width=595, height=842)
        p1.insert_text((50, 80), "Sample printable line 1", fontsize=14)
        p2 = doc.new_page(width=595, height=842)
        p2.insert_text((50, 80), "Page 2 printable line", fontsize=14)
        doc.save(pdf)

    dlg = PdfPrintDialog(pdf, current_page_index=1, lang="pl")
    try:
        assert dlg.resolve_target_pages() == [0, 1]
        dlg._rb_current.setChecked(True)
        assert dlg.resolve_target_pages() == [1]
        dlg._rb_range.setChecked(True)
        dlg._range_edit.setText("1")
        assert dlg.resolve_target_pages() == [0]
        # Grayscale & landscape preview switch cleanly
        dlg._color_combo.setCurrentIndex(1)
        dlg._orient_combo.setCurrentIndex(2)
        assert dlg._preview_stage.pixmap() is not None
    finally:
        dlg.close_document()
        dlg.close()

    # Detect & Copy native text (to clipboard AND as editable overlay)
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab.set_experimental_native_enabled(True)
        tab._native_text_btn.setChecked(True)
        assert len(tab._detected_native_objs) == 0
        tab.detect_native_in_area((0.0, 0.0, 595.0, 842.0))
        assert len(tab._detected_native_objs) >= 1
        obj = tab._detected_native_objs[0]
        assert tab.copy_native_object_to_clipboard(obj) is True
        assert "Sample printable line" in (QApplication.clipboard().text() or "")
        cloned_uid = tab.clone_native_object_as_overlay(obj)
        assert cloned_uid is not None
        assert len(tab.session.all_annotations()) == 1
        tab.undo_stack.undo()
        assert len(tab.session.all_annotations()) == 0
    finally:
        win._viewer_tab.close_all_documents()
        win.close()
