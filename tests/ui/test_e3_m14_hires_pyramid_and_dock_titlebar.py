"""Tests for v0.3.0-m14: custom crisp dock titlebars and 3-tier zero-reload zoom pyramid."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtWidgets import QApplication

from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.viewer.canvas import TiledPageItem
from pedro_editor.ui.viewer.pdf_renderer import AsyncPdfViewportRenderer, FullPageRenderRequest
from pedro_editor.ui.viewer.viewer_tab import _DockTitleBar
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_custom_dock_titlebars_have_large_crisp_buttons(qapp: QApplication) -> None:
    win = MainWindow()
    try:
        win.resize(1280, 800)
        win.show()
        qapp.processEvents()
        vt = win._viewer_tab
        docks = (vt._thumbs_dock, vt._props_dock, vt._objects_dock)
        assert len(vt._dock_titlebars) == 3

        for dock in docks:
            tb = dock.titleBarWidget()
            assert isinstance(tb, _DockTitleBar)
            assert tb.height() >= 30
            assert tb._float_btn.width() >= 22 and tb._float_btn.height() >= 22
            assert tb._close_btn.width() >= 22 and tb._close_btn.height() >= 22
            assert tb._float_btn.iconSize().width() >= 14
            assert tb._close_btn.iconSize().width() >= 14

            for dark in (True, False):
                tb.set_theme(dark)
                assert not tb._float_btn.icon().isNull()
                assert not tb._close_btn.icon().isNull()

            tb.retranslate_ui("pl")
            assert tb._float_btn.toolTip() == tr("viewer_float_panel", "pl")
            assert tb._close_btn.toolTip() == tr("viewer_close_panel", "pl")
            tb.retranslate_ui("en")
            assert tb._float_btn.toolTip() == tr("viewer_float_panel", "en")
            assert tb._close_btn.toolTip() == tr("viewer_close_panel", "en")

            dock.setWindowTitle("Custom Title Test")
            assert tb._title_lbl.text() == "Custom Title Test"

        # Float & close button actions work directly
        vt._thumbs_dock.show()
        qapp.processEvents()
        tb_thumbs = vt._thumbs_dock.titleBarWidget()
        assert isinstance(tb_thumbs, _DockTitleBar)
        assert not vt._thumbs_dock.isFloating()
        tb_thumbs._float_btn.click()
        qapp.processEvents()
        assert vt._thumbs_dock.isFloating()
        tb_thumbs._float_btn.click()
        qapp.processEvents()
        assert not vt._thumbs_dock.isFloating()
        tb_thumbs._close_btn.click()
        qapp.processEvents()
        assert vt._thumbs_dock.isHidden()
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_full_page_hires_l1_pyramid_skips_viewport_hd_and_lru_caches_l2(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf_path = create_large_format_a0_pdf(tmp_path / "pyramid_m14.pdf")
    win = MainWindow()
    try:
        win.resize(1280, 800)
        win.show()
        qapp.processEvents()
        win._viewer_tab.open_document(pdf_path)
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # Wait briefly for background L1 Hi-Res full-page render to arrive
        deadline = time.perf_counter() + 5.0
        while page_item._hires_pixmap is None and time.perf_counter() < deadline:
            qapp.processEvents()
            time.sleep(0.01)

        assert page_item._hires_pixmap is not None
        assert not page_item._hires_pixmap.isNull()
        assert page_item._hires_scale > 0.5
        assert page_item.hires_covers_zoom(page_item._hires_scale * 0.8, dpr=1.0)
        assert page_item.hires_covers_zoom(page_item._hires_scale * 1.10, dpr=1.0)
        assert not page_item.hires_covers_zoom(page_item._hires_scale * 1.25, dpr=1.0)

        # Spy on renderer.submit to prove 0 PDFium L2 jobs inside L1 range
        submitted: list[object] = []
        orig_submit = canvas._pdf_renderer.submit
        canvas._pdf_renderer.submit = lambda req: (submitted.append(req), orig_submit(req))  # type: ignore[method-assign]

        vis_rect = QRectF(100.0, 100.0, 600.0, 400.0)
        page_item.request_hd_viewport(page_item._hires_scale * 0.5, vis_rect, dpr=1.0)
        page_item.request_hd_viewport(page_item._hires_scale * 1.0, vis_rect, dpr=1.0)
        assert submitted == []

        # Deep zoom beyond L1 triggers L2 submit
        deep_zoom = page_item._hires_scale * 4.0
        page_item.request_hd_viewport(deep_zoom, vis_rect, dpr=1.0)
        assert len(submitted) == 1

        # Promote L2 and verify LRU cache serves revisit with 0 new submits
        hd_img = QImage(300, 200, QImage.Format.Format_RGB32)
        hd_img.fill(Qt.GlobalColor.white)
        page_item._promote_hd(
            page_item._generation, deep_zoom, QRectF(0.0, 0.0, 1200.0, 900.0), hd_img
        )
        submitted.clear()
        page_item._hd_pixmap = None  # Simulate moving to another zoom level
        page_item.request_hd_viewport(deep_zoom, vis_rect, dpr=1.0)
        assert submitted == []
        assert page_item._hd_pixmap is not None

        # Standalone AsyncPdfViewportRenderer.submit_full_page emits Format_RGB32 image
        renderer = AsyncPdfViewportRenderer()
        try:
            got: list[tuple[float, QImage]] = []
            renderer.full_page_ready.connect(
                lambda _g, _k, _p, sc, img: got.append((sc, img))
            )
            bounds = page_item.boundingRect()
            renderer.submit_full_page(
                FullPageRenderRequest(
                    generation=1,
                    doc_key="m14_unit",
                    pdf_bytes=pdf_path.read_bytes(),
                    doc_path=None,
                    source_page_index=0,
                    rotation_delta=0,
                    page_width_pt=float(bounds.width()),
                    page_height_pt=float(bounds.height()),
                    max_dim=1024,
                    max_pixels=1_000_000,
                )
            )
            end = time.perf_counter() + 5.0
            while not got and time.perf_counter() < end:
                qapp.processEvents()
                time.sleep(0.01)
            assert len(got) == 1
            sc, img = got[0]
            assert sc > 0.0 and not img.isNull()
            assert img.format() == QImage.Format.Format_RGB32
        finally:
            renderer.shutdown()
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_smooth_zoom_settles_with_zero_dead_wait(qapp: QApplication, tmp_path: Path) -> None:
    pdf_path = create_large_format_a0_pdf(tmp_path / "settle_m14.pdf")
    win = MainWindow()
    try:
        win.resize(1280, 800)
        win.show()
        qapp.processEvents()
        win._viewer_tab.open_document(pdf_path)
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        assert canvas._hd_request_timer.interval() <= 15
        assert canvas._pan_hd_timer.interval() <= 20

        vp_pos = QPointF(canvas.viewport().width() * 0.5, canvas.viewport().height() * 0.5)
        we = QWheelEvent(
            vp_pos,
            vp_pos,
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(we)
        # Drive animation until settled
        for _ in range(30):
            if not canvas._smooth_zoom_timer.isActive():
                break
            canvas._on_smooth_zoom_tick()

        assert not canvas._smooth_zoom_timer.isActive()
        assert not canvas._hd_refine_timer.isActive()
        assert not page_item._interactive_zooming
    finally:
        win._viewer_tab.close_all_documents()
        win.close()
