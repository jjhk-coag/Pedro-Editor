"""Tests for v0.3.0-m18: high-zoom turbo streaming, multi-layer stack, cache & proactive draft."""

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

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QStyleOptionGraphicsItem

from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.viewer import PdfViewerTab
from pedro_editor.ui.viewer.canvas import (
    _MAX_HD_CACHE_BYTES,
    _MAX_HD_CACHE_ENTRIES,
    PdfCanvasView,
    TiledPageItem,
)
from pedro_editor.ui.viewer.pdf_renderer import (
    _SLOW_PAGE_THRESHOLD_MS,
    ViewportRenderRequest,
    _composite_on_white_rgb32,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _create_panoramic_cad_pdf(path: Path, n_lines: int = 600) -> Path:
    """Create a synthetic 5000x1600 pt (3.125:1) panoramic CAD PDF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 5000.0, 1600.0
    rng = random.Random(77)
    with pymupdf.open() as doc:
        page = doc.new_page(width=w, height=h)
        shape = page.new_shape()
        for x in range(0, int(w) + 1, 200):
            shape.draw_line((x, 0), (x, h))
        for y in range(0, int(h) + 1, 200):
            shape.draw_line((0, y), (w, y))
        shape.finish(color=(0.75, 0.78, 0.82), width=0.5)
        for _ in range(n_lines):
            cx = rng.uniform(100, w - 100)
            cy = rng.uniform(100, h - 100)
            ang = rng.uniform(0, math.tau)
            ln = rng.uniform(15, 160)
            shape.draw_line((cx, cy), (cx + ln * math.cos(ang), cy + ln * math.sin(ang)))
        shape.finish(color=(0.08, 0.10, 0.18), width=0.6)
        shape.commit()
        page.draw_rect(pymupdf.Rect(50, 50, w - 50, h - 50), color=(0.1, 0.1, 0.1), width=3.0)
        page.insert_text((200, 180), "PANORAMIC 3:1 CAD 5000x1600", fontsize=44)
        doc.save(path)
    return path


def _wait_until(qapp: QApplication, pred: object, timeout_s: float = 6.0) -> bool:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        qapp.processEvents()
        if pred():  # type: ignore[operator]
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(pred())  # type: ignore[operator]


def _solid_img(w: int, h: int, color: QColor) -> QImage:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(color)
    return img


def test_live_stream_completed_l2_and_draft_during_active_zoom_burst(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Completed L2/draft renders stream immediately mid-burst while keeping settle semantics."""
    a0_pdf = create_large_format_a0_pdf(tmp_path / "stream_m18.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(a0_pdf)
        canvas = tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # Base L0 blue, settled HD green at 2.0x
        page_item._base_pixmap = QPixmap.fromImage(_solid_img(200, 280, QColor(20, 60, 220)))
        page_item._hires_pixmap = None
        page_item._applied_generation = 0
        page_item._promote_hd(
            1, 2.0, QRectF(0.0, 0.0, 1200.0, 1200.0), _solid_img(200, 200, QColor(20, 180, 40))
        )

        # Enter active zoom burst; simulate generation jumping ahead by 4 wheel notches
        page_item.set_interactive_zooming(True)
        page_item._generation = 8

        # Intermediate completed L2 render (gen=4, well behind _generation=8) arrives mid-burst
        red_img = _solid_img(240, 240, QColor(225, 30, 30))
        page_item.apply_hd_viewport(
            4, page_item._doc_key, 0, 8.0, QRectF(0.0, 0.0, 1200.0, 1200.0), red_img
        )

        # Preserves _deferred_hd / _hd_zoom settle contract (m13 invariant)
        assert page_item._deferred_hd is not None
        assert page_item._hd_zoom == 2.0
        # AND immediately streams red bitmap to screen + stores in cache!
        assert page_item._stream_hd_pixmap is not None
        assert page_item._stream_hd_zoom == 8.0
        assert page_item._find_cached_hd(8.0, QRectF(100.0, 100.0, 500.0, 500.0)) is not None

        # Verify paint() actually draws the streamed RED bitmap RIGHT NOW while still zooming
        out = QImage(400, 400, QImage.Format.Format_RGB32)
        out.fill(Qt.GlobalColor.white)
        p = QPainter(out)
        p.scale(8.0, 8.0)
        opt = QStyleOptionGraphicsItem()
        opt.exposedRect = QRectF(0.0, 0.0, 50.0, 50.0)
        page_item.paint(p, opt, None)
        p.end()
        px = QColor.fromRgba(out.pixel(200, 200))
        assert px.red() > 200 and px.green() < 60

        # Draft arrives for newer gen=6 while still zooming -> immediately shown
        yellow_draft = _solid_img(120, 120, QColor(235, 210, 20))
        page_item.apply_hd_draft(
            6, page_item._doc_key, 0, 24.0, QRectF(0.0, 0.0, 200.0, 200.0), yellow_draft
        )
        assert page_item._draft_hd_pixmap is not None

        # Full AA for gen=6 arrives mid-burst -> replaces draft & streams immediately
        cyan_aa = _solid_img(240, 240, QColor(20, 200, 220))
        page_item.apply_hd_viewport(
            6, page_item._doc_key, 0, 24.0, QRectF(0.0, 0.0, 200.0, 200.0), cyan_aa
        )
        assert page_item._draft_hd_pixmap is None
        assert page_item._stream_hd_zoom == 24.0

        # Flushing on settle promotes to _hd_zoom=24.0 and clears stream slot
        assert page_item.flush_deferred_hd() is True
        assert page_item._hd_zoom == 24.0
        assert page_item._stream_hd_pixmap is None
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_retained_multilayer_crisp_stack_during_zoom_out(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Zooming out across multiple levels retains concentric sharp prior layers underneath."""
    a0_pdf = create_large_format_a0_pdf(tmp_path / "stack_m18.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(a0_pdf)
        canvas = tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # L0 = BLUE; concentric cached layers: 2x GREEN, 4x YELLOW, 6x RED; active 8x MAGENTA
        page_item._base_pixmap = QPixmap.fromImage(_solid_img(200, 280, QColor(25, 65, 220)))
        page_item._hires_pixmap = None
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        page_item._store_hd_cache(
            2.0,
            QRectF(100.0, 100.0, 800.0, 800.0),
            QPixmap.fromImage(_solid_img(200, 200, QColor(25, 190, 45))),
        )
        page_item._store_hd_cache(
            4.0,
            QRectF(250.0, 250.0, 500.0, 500.0),
            QPixmap.fromImage(_solid_img(200, 200, QColor(235, 205, 20))),
        )
        page_item._store_hd_cache(
            6.0,
            QRectF(375.0, 375.0, 250.0, 250.0),
            QPixmap.fromImage(_solid_img(200, 200, QColor(225, 35, 35))),
        )
        page_item._hd_pixmap = QPixmap.fromImage(_solid_img(200, 200, QColor(210, 35, 210)))
        page_item._hd_rect = QRectF(450.0, 450.0, 100.0, 100.0)
        page_item._hd_zoom = 8.0
        page_item.set_interactive_zooming(True)

        canvas_img = QImage(1000, 1000, QImage.Format.Format_RGB32)
        canvas_img.fill(Qt.GlobalColor.white)
        p2 = QPainter(canvas_img)
        p2.scale(1.0, 1.0)
        opt2 = QStyleOptionGraphicsItem()
        opt2.exposedRect = QRectF(0.0, 0.0, 1000.0, 1000.0)
        page_item.paint(p2, opt2, None)
        p2.end()

        # Outside 2x layer (50, 50) -> BLUE L0 base
        px_l0 = QColor.fromRgba(canvas_img.pixel(50, 50))
        assert px_l0.blue() > 180 and px_l0.red() < 60
        # Inside 2x layer (150, 150) -> GREEN (crisp 2x layer, NOT L0!)
        px_2x = QColor.fromRgba(canvas_img.pixel(150, 150))
        assert px_2x.green() > 160 and px_2x.blue() < 80
        # Inside 4x layer (300, 300) -> YELLOW
        px_4x = QColor.fromRgba(canvas_img.pixel(300, 300))
        assert px_4x.red() > 200 and px_4x.green() > 180 and px_4x.blue() < 60
        # Inside 6x layer (400, 400) -> RED
        px_6x = QColor.fromRgba(canvas_img.pixel(400, 400))
        assert px_6x.red() > 200 and px_6x.green() < 60 and px_6x.blue() < 60
        # Inside 8x center (500, 500) -> MAGENTA
        px_8x = QColor.fromRgba(canvas_img.pixel(500, 500))
        assert px_8x.red() > 180 and px_8x.blue() > 180 and px_8x.green() < 60
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_smart_byte_budgeted_hd_cache_covering_zoom_out_and_settled_overscan(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify 24-entry/160MB cache cap, covering zoom-out hits, 11% settled overscan & clear."""
    assert _MAX_HD_CACHE_ENTRIES == 24
    assert _MAX_HD_CACHE_BYTES <= 160 * 1024 * 1024

    a0_pdf = create_large_format_a0_pdf(tmp_path / "cache_m18.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(a0_pdf)
        canvas = tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0

        # 1) Entry cap (<= 24)
        small_pm = QPixmap.fromImage(_solid_img(64, 64, QColor(240, 240, 240)))
        for i in range(32):
            page_item._store_hd_cache(2.0 + i * 0.5, QRectF(10.0, 10.0, 100.0, 100.0), small_pm)
        assert len(page_item._hd_cache) == _MAX_HD_CACHE_ENTRIES
        assert page_item._hd_cache_bytes > 0
        assert page_item._hd_cache_bytes <= _MAX_HD_CACHE_BYTES

        # 2) Byte budget cap (<= 160 MB even with fewer than 24 large entries)
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        big_pm = QPixmap.fromImage(_solid_img(3000, 3000, QColor(250, 250, 250)))  # ~36 MB each
        for i in range(8):
            page_item._store_hd_cache(4.0 + i, QRectF(10.0, 10.0, 200.0, 200.0), big_pm)
        assert len(page_item._hd_cache) <= 5
        assert page_item._hd_cache_bytes <= _MAX_HD_CACHE_BYTES

        # 3) Covering higher-res cached bitmap served on zoom-out with 0 ms / 0 submits!
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        hi_pm = QPixmap.fromImage(_solid_img(400, 300, QColor(200, 220, 240)))
        exact_pm = QPixmap.fromImage(_solid_img(400, 300, QColor(220, 240, 200)))
        page_item._store_hd_cache(16.0, QRectF(300.0, 300.0, 400.0, 300.0), hi_pm)

        submitted: list[ViewportRenderRequest] = []
        orig_submit = canvas._pdf_renderer.submit
        canvas._pdf_renderer.submit = lambda req: (submitted.append(req), orig_submit(req))  # type: ignore[method-assign]

        # Request 10.0x inside covered 16.0x rect (ratio 1.6x <= 2.25x) -> 0 ms cache hit!
        page_item.request_hd_viewport(10.0, QRectF(350.0, 350.0, 280.0, 200.0), dpr=1.5)
        assert submitted == []
        assert page_item._hd_zoom == 16.0

        # When both exact 10.0x and higher 16.0x cover the rect, closer 10.0x wins
        page_item._store_hd_cache(10.0, QRectF(300.0, 300.0, 400.0, 300.0), exact_pm)
        found = page_item._find_cached_hd(10.0, QRectF(350.0, 350.0, 280.0, 200.0))
        assert found is not None
        assert found[0] == 10.0

        # 4) Settled high-zoom AA gets ~10-12% overscan; draft/mid-burst gets 0% overscan
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        page_item._hd_pixmap = None
        page_item._hd_zoom = 0.0
        canvas._pdf_renderer._page_render_ms[(page_item._doc_key, 0)] = 5.0

        # Mid-burst (interactive=True) -> 0% overscan on both draft and aa_clip
        submitted.clear()
        page_item.set_interactive_zooming(True)
        vis = QRectF(500.0, 500.0, 200.0, 150.0)
        page_item.request_hd_viewport(8.0, vis, dpr=1.0)
        assert len(submitted) == 1
        req_burst = submitted[-1]
        assert req_burst.clip_scene_rect == vis
        assert req_burst.aa_clip_scene_rect is None

        # Settled (interactive=False) with large jump -> draft=0% overscan, Pass-2 AA=~11% overscan
        submitted.clear()
        page_item.set_interactive_zooming(False)
        page_item._inflight_hd_spec = None
        page_item.request_hd_viewport(24.0, QRectF(500.0, 500.0, 50.0, 35.0), dpr=1.0)
        assert len(submitted) == 1
        req_settled = submitted[-1]
        assert req_settled.draft is True
        assert req_settled.clip_scene_rect == QRectF(500.0, 500.0, 50.0, 35.0)
        assert req_settled.aa_clip_scene_rect is not None
        assert req_settled.aa_clip_scene_rect.width() > 50.0 * 1.18
        assert req_settled.aa_clip_scene_rect.width() < 50.0 * 1.26

        # 5) clear_buffers() cleans everything cleanly
        page_item.clear_buffers()
        assert len(page_item._hd_cache) == 0
        assert page_item._hd_cache_bytes == 0
        assert page_item._stream_hd_pixmap is None
        assert page_item._hd_pixmap is None
        assert page_item._draft_hd_pixmap is None
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_proactive_draft_pass1_on_large_jump_or_25ms_ema_and_auto_chain_aa(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Proactive 0.5x draft triggers on ratio >= 1.6x OR EMA >= 25 ms, auto-chaining 100% AA."""
    assert _SLOW_PAGE_THRESHOLD_MS == 25.0

    # Verify in-place white RGB32 compositing accuracy on transparent ARGB32
    argb = QImage(32, 32, QImage.Format.Format_ARGB32)
    argb.fill(Qt.GlobalColor.transparent)
    comp = _composite_on_white_rgb32(argb)
    assert comp.format() == QImage.Format.Format_RGB32
    px = QColor.fromRgba(comp.pixel(10, 10))
    assert px.red() == 255 and px.green() == 255 and px.blue() == 255

    a0_pdf = create_large_format_a0_pdf(tmp_path / "proactive_m18.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(a0_pdf)
        canvas = tab._canvas
        canvas._hires_idle_timer.stop()
        canvas._pan_hd_timer.stop()
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        renderer = canvas._pdf_renderer
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        # Fast page EMA (10 ms < 25 ms): small 1.2x step skips draft; 2.0x jump triggers draft!
        renderer._page_render_ms[(page_item._doc_key, page_item._source_page_index)] = 10.0
        assert renderer.is_slow_page(page_item._doc_key, page_item._source_page_index) is False

        # Anchor current displayed zoom at 2.0x
        page_item._promote_hd(
            1, 2.0, QRectF(0.0, 0.0, 2000.0, 2000.0), _solid_img(200, 200, QColor(255, 255, 255))
        )
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0

        submitted: list[ViewportRenderRequest] = []
        orig_submit = renderer.submit
        renderer.submit = lambda req: (submitted.append(req), orig_submit(req))  # type: ignore[method-assign]

        # Small 1.2x step (2.0 -> 2.4): ratio=1.2 < 1.6 and EMA < 25 ms -> single-pass AA
        page_item.request_hd_viewport(2.4, QRectF(200.0, 200.0, 400.0, 300.0), dpr=1.0)
        assert len(submitted) == 1
        assert submitted[-1].draft is False
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        # Large 3.3x jump (2.4 -> 8.0): ratio >= 1.6 -> proactive Pass-1 draft + Pass-2 AA!
        drafts: list[int] = []
        finals: list[int] = []
        renderer.viewport_draft_ready.connect(lambda g, *_args: drafts.append(g))
        renderer.viewport_ready.connect(lambda g, *_args: finals.append(g))
        submitted.clear()

        page_item.request_hd_viewport(8.0, QRectF(300.0, 300.0, 150.0, 100.0), dpr=1.5)
        assert len(submitted) == 1
        assert submitted[-1].draft is True
        target_gen = page_item._generation
        assert _wait_until(
            qapp,
            lambda: target_gen in drafts and target_gen in finals,
            timeout_s=5.0,
        )
        assert page_item._draft_hd_pixmap is None

        # Slow page threshold at 25 ms triggers draft even on tiny 1.15x step!
        renderer._page_render_ms[(page_item._doc_key, page_item._source_page_index)] = 25.0
        assert renderer.is_slow_page(page_item._doc_key, page_item._source_page_index) is True
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        submitted.clear()
        page_item.request_hd_viewport(9.2, QRectF(300.0, 300.0, 120.0, 80.0), dpr=1.5)
        assert len(submitted) == 1
        assert submitted[-1].draft is True
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_high_zoom_multi_level_zero_drift_golden_rules_a0_and_panoramic(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify 0.000 px drift across 200%->6400%->50%, 0 ms zoom-out cache hits & golden rules."""
    zoom_src = inspect.getsource(PdfCanvasView.zoom_at)
    assert "blockSignals" not in zoom_src
    assert "setUpdatesEnabled" not in zoom_src

    a0_pdf = create_large_format_a0_pdf(tmp_path / "drift_m18_a0.pdf")
    pano_pdf = _create_panoramic_cad_pdf(tmp_path / "drift_m18_pano.pdf")

    win = MainWindow()
    try:
        win.resize(1280, 760)
        win.show()
        qapp.processEvents()

        for pdf_path in (a0_pdf, pano_pdf):
            win._viewer_tab.open_document(pdf_path)
            canvas = win._viewer_tab._canvas
            page_item = canvas.page_item
            assert isinstance(page_item, TiledPageItem)
            renderer = canvas._pdf_renderer

            assert _wait_until(
                qapp, lambda pi=page_item: pi._hires_pixmap is not None, timeout_s=6.0
            )
            canvas.set_zoom(0.5)
            canvas.centerOn(page_item.boundingRect().center())
            qapp.processEvents()
            assert _wait_until(qapp, lambda r=renderer: not r.is_busy(), timeout_s=5.0)

            vp_pos = QPointF(canvas.viewport().width() * 0.43, canvas.viewport().height() * 0.47)
            inv0, ok0 = canvas.viewportTransform().inverted()
            assert ok0
            anchor_scene = inv0.map(vp_pos)

            # Multi-level zoom-in: 200% -> 800% -> 2400% -> 6400%
            for z in (2.0, 8.0, 24.0, 64.0):
                canvas.zoom_at(z, vp_pos, interactive=False, anchor_scene=anchor_scene)
                assert not canvas._pan_hd_timer.isActive()
                drift = canvas.viewportTransform().map(anchor_scene) - vp_pos
                assert math.hypot(drift.x(), drift.y()) <= 0.01, (
                    f"Drift > 0.01 px on {pdf_path.name} zoom-in z={z}: {drift}"
                )
                assert _wait_until(qapp, lambda r=renderer: not r.is_busy(), timeout_s=5.0)

            # Multi-level zoom-out: 2400% -> 800% -> 200% -> 50% with slight hand jitter
            submitted: list[ViewportRenderRequest] = []
            orig_submit = renderer.submit

            def _spy_submit(
                req: ViewportRenderRequest,
                _log: list[ViewportRenderRequest] = submitted,
                _orig: object = orig_submit,
            ) -> None:
                _log.append(req)
                _orig(req)  # type: ignore[operator]

            renderer.submit = _spy_submit  # type: ignore[method-assign]
            try:
                for idx, z in enumerate((24.0, 8.0, 2.0, 0.5)):
                    jitter_vp = QPointF(vp_pos.x() + (idx % 2) * 6.0, vp_pos.y() - (idx % 2) * 5.0)
                    canvas.zoom_at(z, jitter_vp, interactive=False, anchor_scene=anchor_scene)
                    drift = canvas.viewportTransform().map(anchor_scene) - jitter_vp
                    assert math.hypot(drift.x(), drift.y()) <= 0.01, (
                        f"Drift > 0.01 px on {pdf_path.name} zoom-out z={z}: {drift}"
                    )
                # Every zoom-out level MUST hit _hd_cache or L1 with 0 PDFium submits!
                assert submitted == [], f"Unexpected zoom-out renders on {pdf_path.name}"
            finally:
                renderer.submit = orig_submit  # type: ignore[method-assign]

            assert page_item._hd_cache_bytes <= _MAX_HD_CACHE_BYTES
            canvas.clear_page()
            assert page_item._hd_cache_bytes == 0
            assert len(page_item._hd_cache) == 0
    finally:
        win._viewer_tab.close_all_documents()
        win._viewer_tab._canvas.shutdown_renderer()
        win.close()
        assert not win._viewer_tab._canvas._pdf_renderer._thread.isRunning()
        assert len(win._viewer_tab._canvas._pdf_renderer._qtpdf_docs) == 0
