"""Tests for v0.3.0-m15: PDF-XChange-grade zero-GIL QPdfPageRenderer zoom engine."""

from __future__ import annotations

import inspect
import math
import os
import random
import time
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication, QStyleOptionGraphicsItem

from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.viewer.canvas import MAX_ZOOM, PdfCanvasView, TiledPageItem
from pedro_editor.ui.viewer.pdf_renderer import (
    HAS_QTPDF,
    MAX_VIEWPORT_BITMAP_SIDE,
    AsyncPdfViewportRenderer,
    ViewportRenderRequest,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _create_panoramic_3to1_cad_pdf(path: Path, n_lines: int = 800) -> Path:
    """Create a synthetic 5000x1600 pt (~3.125:1) railway/panoramic CAD PDF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 5000.0, 1600.0
    rng = random.Random(42)
    with pymupdf.open() as doc:
        page = doc.new_page(width=w, height=h)
        shape = page.new_shape()
        for x in range(0, int(w) + 1, 200):
            shape.draw_line((x, 0), (x, h))
        for y in range(0, int(h) + 1, 200):
            shape.draw_line((0, y), (w, y))
        shape.finish(color=(0.75, 0.78, 0.82), width=0.5)
        for _ in range(n_lines):
            x = rng.uniform(100, w - 100)
            y = rng.uniform(100, h - 100)
            ang = rng.uniform(0, math.tau)
            ln = rng.uniform(15, 160)
            shape.draw_line((x, y), (x + ln * math.cos(ang), y + ln * math.sin(ang)))
        shape.finish(color=(0.08, 0.10, 0.18), width=0.6)
        shape.commit()
        page.draw_rect(pymupdf.Rect(50, 50, w - 50, h - 50), color=(0.1, 0.1, 0.1), width=3.0)
        page.insert_text((200, 180), "PANORAMIC 3:1 CAD 5000x1600", fontsize=44)
        doc.save(path)
    return path


def _wait_until(qapp: QApplication, pred: object, timeout_s: float = 5.0) -> bool:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        qapp.processEvents()
        if pred():  # type: ignore[operator]
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(pred())  # type: ignore[operator]


def test_qtpdf_renderer_uses_cpp_pagerenderer_white_paper_rgb32_and_6400_zoom(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify QPdfDocument.load(QBuffer) works, paper stays white, and 6400% zoom succeeds."""
    assert HAS_QTPDF is True
    assert MAX_VIEWPORT_BITMAP_SIDE >= 4096

    a0_pdf = create_large_format_a0_pdf(tmp_path / "a0_m15.pdf")
    pano_pdf = _create_panoramic_3to1_cad_pdf(tmp_path / "pano_m15.pdf")

    renderer = AsyncPdfViewportRenderer()
    try:
        assert renderer._qtpdf_renderer is not None
        got: list[tuple[int, str, float, QRectF, QImage]] = []
        renderer.viewport_ready.connect(
            lambda gen, dk, _pi, z, r, img: got.append((gen, dk, z, r, img))
        )

        # Render both A0 and Panoramic 3:1 at dpr=1.0 and dpr=1.5 up to 6400% (MAX_ZOOM=64.0)
        a0_bytes = a0_pdf.read_bytes()
        pano_bytes = pano_pdf.read_bytes()
        cases = [
            ("a0_doc", a0_bytes, 2383.94, 3370.39, 1.0, 1.5, QRectF(5, 5, 400, 300)),
            ("a0_doc", a0_bytes, 2383.94, 3370.39, 64.0, 1.5, QRectF(150, 150, 15, 15)),
            ("pano_doc", pano_bytes, 5000.0, 1600.0, 1.0, 1.5, QRectF(5, 5, 600, 350)),
            ("pano_doc", pano_bytes, 5000.0, 1600.0, 64.0, 1.0, QRectF(200, 130, 15, 15)),
            ("pano_doc", pano_bytes, 5000.0, 1600.0, 64.0, 1.5, QRectF(200, 130, 15, 15)),
        ]
        for gen, (dk, data, pw, ph, z, dpr, clip) in enumerate(cases, start=1):
            before = len(got)
            renderer.submit(
                ViewportRenderRequest(
                    generation=gen,
                    doc_key=dk,
                    pdf_bytes=data,
                    doc_path=None,
                    source_page_index=0,
                    rotation_delta=0,
                    page_width_pt=pw,
                    page_height_pt=ph,
                    zoom=z,
                    dpr=dpr,
                    clip_scene_rect=clip,
                )
            )
            assert _wait_until(qapp, lambda b=before: len(got) > b, timeout_s=5.0)
            _g, _dk, _z, _rect, img = got[-1]
            assert not img.isNull()
            assert img.format() == QImage.Format.Format_RGB32

        # QtPdf actually opened both docs (NEVER silently fell back to PyMuPDF!)
        assert "a0_doc" in renderer._qtpdf_docs
        assert "pano_doc" in renderer._qtpdf_docs
        assert not renderer._thread.isRunning()

        # White-paper verification (NOT solid black paper from raw ARGB32->RGB32 conversion!)
        # Corner (5, 5) on both A0 and Panoramic is pure white paper outside grid/border.
        a0_img = got[0][4]
        pano_img = got[2][4]
        for sample_img in (a0_img, pano_img):
            px = QColor.fromRgba(sample_img.pixel(8, 8))
            assert px.red() >= 245 and px.green() >= 245 and px.blue() >= 245

        # Synchronous unit fallback helper _worker._render_one ALSO produces white RGB32 via QtPdf
        sync_res = renderer._worker._render_one(
            ViewportRenderRequest(
                generation=99,
                doc_key="sync_chk",
                pdf_bytes=a0_pdf.read_bytes(),
                doc_path=None,
                source_page_index=0,
                rotation_delta=0,
                page_width_pt=2383.94,
                page_height_pt=3370.39,
                zoom=1.0,
                dpr=1.5,
                clip_scene_rect=QRectF(5, 5, 180, 180),
            )
        )
        assert sync_res is not None
        assert sync_res[1].format() == QImage.Format.Format_RGB32
        px_sync = QColor.fromRgba(sync_res[1].pixel(8, 8))
        assert px_sync.red() >= 245 and px_sync.green() >= 245 and px_sync.blue() >= 245
        assert "sync_chk" in renderer._worker._docs

        # Zero Windows file lock: both source PDFs can be deleted while renderer holds bytes
        a0_pdf.unlink()
        pano_pdf.unlink()
        assert not a0_pdf.exists()
        assert not pano_pdf.exists()
    finally:
        renderer.shutdown()
        assert not renderer._thread.isRunning()
        assert len(renderer._qtpdf_docs) == 0


def test_panoramic_3to1_l1_hires_covers_100pct_at_dpr_15_and_clear_page_releases_ram(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Panoramic 5000x1600 L1 uses max_dim=10240 (covers z=1.0@dpr=1.5) & clear_page frees RAM."""
    pano_pdf = _create_panoramic_3to1_cad_pdf(tmp_path / "pano_l1_m15.pdf")
    win = MainWindow()
    try:
        win.resize(1400, 820)
        win.show()
        qapp.processEvents()
        win._viewer_tab.open_document(pano_pdf)
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # L1 is idle-scheduled so initial view renders first without contention
        assert _wait_until(
            qapp, lambda: page_item._hires_pixmap is not None, timeout_s=6.0
        )
        assert page_item._hires_pixmap is not None
        assert page_item._hires_pixmap.width() >= 9000
        assert page_item._hires_scale >= 1.80
        # Previously broken in m14 (scale=1.229 -> failed at z=1.0 @ dpr=1.5!)
        assert page_item.hires_covers_zoom(1.0, dpr=1.5)
        assert page_item.hires_covers_zoom(1.35, dpr=1.5)

        # Verify bounded RAM: clear_page explicitly releases all pixmaps and caches
        canvas.clear_page()
        assert canvas.page_item is None
        assert page_item._hires_pixmap is None
        assert page_item._hd_pixmap is None
        assert page_item._draft_hd_pixmap is None
        assert len(page_item._hd_cache) == 0
        assert page_item._base_pixmap.isNull()
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_retained_crisp_center_during_zoom_out_and_adaptive_two_pass_draft(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Zoom-out keeps prior crisp AA center visible; slow pages auto-chain Pass-1 draft -> AA."""
    a0_pdf = create_large_format_a0_pdf(tmp_path / "retain_m15.pdf")
    win = MainWindow()
    try:
        win.resize(1280, 800)
        win.show()
        qapp.processEvents()
        win._viewer_tab.open_document(a0_pdf)
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # 1) Retained crisp prior center stays visible during interactive zoom-out
        # Make L0/L1 blue and prior crisp HD center red -> painting at wider rect while
        # _interactive_zooming=True MUST show red center (not overwrite with blurry blue!)
        l0_img = QImage(200, 280, QImage.Format.Format_RGB32)
        l0_img.fill(QColor(20, 60, 220))
        page_item._base_pixmap = QPixmap.fromImage(l0_img)
        page_item._hires_pixmap = None

        hd_img = QImage(200, 200, QImage.Format.Format_RGB32)
        hd_img.fill(QColor(220, 30, 30))
        page_item._hd_pixmap = QPixmap.fromImage(hd_img)
        page_item._hd_rect = QRectF(500.0, 500.0, 400.0, 400.0)
        page_item._hd_zoom = 2.0
        page_item.set_interactive_zooming(True)

        out = QImage(600, 600, QImage.Format.Format_RGB32)
        out.fill(Qt.GlobalColor.white)
        p = QPainter(out)
        p.scale(0.5, 0.5)  # zoom out from 2.0 -> 0.5 (scene 0..1200 -> px 0..600)
        opt = QStyleOptionGraphicsItem()
        opt.exposedRect = QRectF(0.0, 0.0, 1200.0, 1200.0)
        page_item.paint(p, opt, None)
        p.end()

        # Center pixel (scene 700,700 -> px 350,350) MUST be red (retained crisp HD center!)
        center_px = QColor.fromRgba(out.pixel(350, 350))
        assert center_px.red() > 200 and center_px.blue() < 50
        # Outer ring pixel (scene 100,100 -> px 50,50) MUST be blue (L0 base!)
        outer_px = QColor.fromRgba(out.pixel(50, 50))
        assert outer_px.blue() > 180 and outer_px.red() < 50

        # 2) Adaptive 2-pass: simulate slow page (>= 60 ms EMA) -> emits draft THEN auto-chains AA
        renderer = canvas._pdf_renderer
        drafts: list[tuple[int, QImage]] = []
        finals: list[tuple[int, QImage]] = []
        renderer.viewport_draft_ready.connect(
            lambda g, _dk, _pi, _z, _r, im: drafts.append((g, im))
        )
        renderer.viewport_ready.connect(lambda g, _dk, _pi, _z, _r, im: finals.append((g, im)))

        renderer._page_render_ms[(page_item._doc_key, page_item._source_page_index)] = 140.0
        assert renderer.is_slow_page(page_item._doc_key, page_item._source_page_index) is True
        page_item.set_interactive_zooming(False)
        page_item._hd_cache.clear()
        page_item.request_hd_viewport(4.0, QRectF(100.0, 100.0, 400.0, 300.0), dpr=1.0)
        target_gen = page_item._generation

        assert _wait_until(
            qapp,
            lambda: any(g == target_gen for g, _ in drafts)
            and any(g == target_gen for g, _ in finals),
            timeout_s=5.0,
        )
        draft_img = next(im for g, im in drafts if g == target_gen)
        final_img = next(im for g, im in finals if g == target_gen)
        assert not draft_img.isNull()
        assert not final_img.isNull()
        # Draft is 0.5x resolution of full AA
        assert draft_img.width() < final_img.width()
        # Final AA clears draft buffer automatically
        assert page_item._draft_hd_pixmap is None
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_zero_anchor_drift_on_a0_and_panoramic_and_golden_rules(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Anchor drift <= 0.5 px across 0.15x..64x on A0 & panoramic; no forbidden Qt calls."""
    # Golden rule check: zoom_at must never call blockSignals or setUpdatesEnabled
    zoom_src = inspect.getsource(PdfCanvasView.zoom_at)
    assert "blockSignals" not in zoom_src
    assert "setUpdatesEnabled" not in zoom_src

    a0_pdf = create_large_format_a0_pdf(tmp_path / "drift_a0.pdf")
    pano_pdf = _create_panoramic_3to1_cad_pdf(tmp_path / "drift_pano.pdf")

    win = MainWindow()
    try:
        win.resize(1360, 820)
        win.show()
        qapp.processEvents()
        for pdf_path in (a0_pdf, pano_pdf):
            win._viewer_tab.open_document(pdf_path)
            qapp.processEvents()
            canvas = win._viewer_tab._canvas
            page_item = canvas.page_item
            assert isinstance(page_item, TiledPageItem)

            canvas.set_zoom(0.5)
            canvas.centerOn(page_item.boundingRect().center())
            qapp.processEvents()

            vp_pos = QPointF(canvas.viewport().width() * 0.37, canvas.viewport().height() * 0.61)
            inv0, ok0 = canvas.viewportTransform().inverted()
            assert ok0
            anchor_scene = inv0.map(vp_pos)

            # Multi-step zoom in and out up to 6400% (MAX_ZOOM)
            for z in (0.2, 0.5, 1.0, 2.5, 8.0, 24.0, MAX_ZOOM, 4.0, 0.8):
                canvas.zoom_at(z, vp_pos, interactive=True, anchor_scene=anchor_scene)
                drift = canvas.viewportTransform().map(anchor_scene) - vp_pos
                assert math.hypot(drift.x(), drift.y()) <= 0.5, (
                    f"Drift > 0.5 px on {pdf_path.name} at z={z}: {drift}"
                )

            # Ctrl+Wheel burst settles fast with <= 0.5 px drift
            for _ in range(5):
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
            for _ in range(15):
                if not canvas._smooth_zoom_timer.isActive():
                    break
                canvas._on_smooth_zoom_tick()
            assert not canvas._smooth_zoom_timer.isActive()
            drift_w = canvas.viewportTransform().map(anchor_scene) - vp_pos
            assert math.hypot(drift_w.x(), drift_w.y()) <= 0.5
    finally:
        win._viewer_tab.close_all_documents()
        win.close()
