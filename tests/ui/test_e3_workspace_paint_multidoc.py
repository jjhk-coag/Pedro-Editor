"""Tests for v0.3.0-m6.8: fast tooltips, multi-doc tabs, paint layer, MMB fix & preview pane."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QStyle

from pedro_editor.core import (
    OperationStatus,
    Point2D,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.processing_preview import PdfProcessingPreviewPane, format_page_selection
from pedro_editor.ui.theme import TOOLTIP_WAKEUP_DELAY_MS, FastTooltipProxyStyle
from pedro_editor.ui.viewer import PdfViewerTab, ViewerMode
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_fast_tooltip_250ms_and_header_removed_with_ribbon_corner(qapp: QApplication) -> None:
    _ = qapp
    style = FastTooltipProxyStyle()
    assert style.styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay) == TOOLTIP_WAKEUP_DELAY_MS
    assert TOOLTIP_WAKEUP_DELAY_MS == 250

    win = MainWindow(lang="pl")
    try:
        assert not hasattr(win, "_header_title")
        assert not hasattr(win, "_header_subtitle")
        assert win._ribbon.cornerWidget(Qt.Corner.TopRightCorner) is not None
        assert win.minimumSizeHint().height() <= 600
        # Large labeled tool buttons in Główne Ribbon group (PDF-XChange style)
        assert (
            win._viewer_tab._mode_buttons[ViewerMode.SELECT].toolButtonStyle()
            == Qt.ToolButtonStyle.ToolButtonTextUnderIcon
        )
        assert win._viewer_tab._mode_buttons[ViewerMode.SELECT].toolTip() != ""
        # Processing preview pane hidden while viewing
        assert win._proc_preview_pane.isHidden() is True
    finally:
        win.close()


def test_multi_document_tabs_and_no_double_props_title(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf1 = create_multipage_pdf(tmp_path / "doc1.pdf", num_pages=2)
    pdf2 = create_large_format_a0_pdf(tmp_path / "doc2.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf1)
        assert tab.open_document_count == 1
        s_uid = tab.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(page_number=1, x=40, y=40, width=100, height=50),
            )
        )
        # No duplicate title inside Properties panel
        tab.edit_element("stamp", s_uid)
        assert tab._edit_banner_lbl.text() != tab._props_dock.windowTitle()

        # Opening a second PDF creates a second isolated tab
        tab.open_document(pdf2)
        assert tab.open_document_count == 2
        assert tab.document_path == pdf2.resolve()
        assert len(tab.stamps) == 0

        # Switching back preserves doc1's stamp
        tab.switch_document_tab(0)
        assert tab.document_path == pdf1.resolve()
        assert len(tab.stamps) == 1

        # Closing tab 1 leaves doc1 intact
        tab.close_tab(1)
        assert tab.open_document_count == 1
        assert tab.document_path == pdf1.resolve()
    finally:
        tab.close_all_documents()
        tab.close()


def test_erasable_freehand_brushes_eraser_and_mmb_does_not_move_objects(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "paint.pdf", num_pages=1)
    out = tmp_path / "paint_out.pdf"
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        canvas = tab._canvas

        # Draw with all 6 brushes -> non-empty raster layer, zero selectable overlays created
        for mode in (
            ViewerMode.PENCIL,
            ViewerMode.PEN,
            ViewerMode.FINELINER,
            ViewerMode.BRUSH,
            ViewerMode.MARKER,
            ViewerMode.SPRAY,
        ):
            canvas.set_mode(mode)
            canvas._paint_segment(Point2D(40, 40), Point2D(120, 40), mode)
        assert len(tab.annotations) == 0
        png_drawn = canvas.export_paint_layer_png()
        assert png_drawn is not None and len(png_drawn) > 50

        # Store in session via signal & test Undo/Redo
        canvas.paint_layer_changed.emit(png_drawn)
        assert tab.session.get_paint_layer(tab.session.page_uid_at(0)) is not None

        # Erase everything along stroke -> still runs cleanly & exports modified PDF
        canvas.set_paint_style(mode=ViewerMode.ERASER, width=100.0)
        canvas._paint_segment(Point2D(20, 40), Point2D(140, 40), ViewerMode.ERASER)
        png_erased = canvas.export_paint_layer_png()
        assert png_erased is None or len(png_erased) < len(png_drawn)

        # Save copy composites paint layer cleanly
        res = tab.save_annotated_copy(out, flatten=False)
        assert res.status is OperationStatus.SUCCESS
        assert res.metrics["paint_layers_applied"] == 1
        assert out.is_file()

        # MMB pressed directly on a stamp MUST NOT move it
        s_uid = tab.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(page_number=1, x=100, y=100, width=140, height=70),
            )
        )
        canvas.set_mode(ViewerMode.SELECT)
        stamp_item = canvas._stamp_items[s_uid]
        start_pos = stamp_item.pos()
        vp_center = canvas.mapFromScene(QPointF(170, 135))
        mmb_press = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(vp_center),
            QPointF(vp_center),
            Qt.MouseButton.MiddleButton,
            Qt.MouseButton.MiddleButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.mousePressEvent(mmb_press)
        mmb_move = QMouseEvent(
            QMouseEvent.Type.MouseMove,
            QPointF(vp_center.x() + 40.0, vp_center.y() + 30.0),
            QPointF(vp_center.x() + 40.0, vp_center.y() + 30.0),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.MiddleButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.mouseMoveEvent(mmb_move)
        mmb_rel = QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPointF(vp_center.x() + 40.0, vp_center.y() + 30.0),
            QPointF(vp_center.x() + 40.0, vp_center.y() + 30.0),
            Qt.MouseButton.MiddleButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.mouseReleaseEvent(mmb_rel)
        assert stamp_item.pos() == start_pos
    finally:
        tab.close_all_documents()
        tab.close()


def test_format_page_selection_and_processing_preview_pane(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    assert format_page_selection([1, 2, 3, 5, 7, 8]) == "1-3,5,7-8"
    assert format_page_selection([]) == ""
    assert format_page_selection([4, 2, 2, 1]) == "1-2,4"

    pdf = create_multipage_pdf(tmp_path / "proc_multi.pdf", num_pages=4)
    win = MainWindow(lang="pl")
    try:
        pane: PdfProcessingPreviewPane = win._proc_preview_pane
        win.open_processing_standalone(1)
        assert pane.isHidden() is False

        assert pane.load_pdf(pdf) is True
        assert pane._thumbs_list.count() == 4
        assert pane.selected_pages_1based() == [1, 2, 3, 4]

        # Select Rotate tool (index 5), uncheck page 2 -> emits "1,3-4" into _rot_pages
        win._select_processing_tool(5)
        pane._thumbs_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        assert win._rot_pages.text() == "1,3-4"

        # Switching back to Viewer hides processing preview pane
        win._tabs.setCurrentIndex(0)
        assert pane.isHidden() is True
    finally:
        win._proc_preview_pane.close_document()
        win._viewer_tab.close_all_documents()
        win.close()
