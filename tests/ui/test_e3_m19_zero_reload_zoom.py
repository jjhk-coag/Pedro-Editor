"""Tests for v0.3.0-m19: zero-visible-reload cursor-foveated predictive zoom engine."""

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

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication, QStyleOptionGraphicsItem

from pedro_editor.ui.viewer import PdfViewerTab
from pedro_editor.ui.viewer.canvas import (
    _MAX_FOVEA_CACHE_BYTES,
    _MAX_FOVEA_CACHE_ENTRIES,
    _MAX_HD_CACHE_BYTES,
    _MAX_HD_CACHE_ENTRIES,
    PdfCanvasView,
    TiledPageItem,
)
from pedro_editor.ui.viewer.pdf_renderer import (
    AsyncPdfViewportRenderer,
    FullPageRenderRequest,
    RenderPriority,
    ViewportRenderRequest,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _create_dense_panoramic_pdf(path: Path, n_lines: int = 800) -> Path:
    """Create a synthetic 5000x1600 pt panoramic CAD PDF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 5000.0, 1600.0
    rng = random.Random(19)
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
            ln = rng.uniform(20, 160)
            shape.draw_line((cx, cy), (cx + ln * math.cos(ang), cy + ln * math.sin(ang)))
        shape.finish(color=(0.08, 0.10, 0.18), width=0.6)
        shape.commit()
        page.draw_rect(pymupdf.Rect(50, 50, w - 50, h - 50), color=(0.1, 0.1, 0.1), width=3.0)
        page.insert_text((200, 180), "ZERO RELOAD FOVEATED CAD 5000x1600", fontsize=44)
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


def _make_vp_req(
    pdf_bytes: bytes,
    *,
    gen: int = 1,
    zoom: float = 4.0,
    priority: RenderPriority = RenderPriority.INTERACTIVE_VP,
    speculative: bool = False,
    cache_bucket: str = "vp",
    slot_tag: str = "",
    draft: bool = False,
) -> ViewportRenderRequest:
    return ViewportRenderRequest(
        generation=gen,
        doc_key="prio_doc",
        pdf_bytes=pdf_bytes,
        doc_path=None,
        source_page_index=0,
        rotation_delta=0,
        page_width_pt=5000.0,
        page_height_pt=1600.0,
        zoom=zoom,
        dpr=1.0,
        clip_scene_rect=QRectF(400.0, 400.0, 200.0, 150.0),
        draft=draft,
        priority=priority,
        speculative=speculative,
        cache_bucket=cache_bucket,
        slot_tag=slot_tag,
    )


def test_priority_queue_ordering_preemption_and_speculative_isolation(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify 5-tier priority ordering, preemption, slot dedup, no draft, and no EMA pollution."""
    assert (
        RenderPriority.INTERACTIVE_VP
        < RenderPriority.CTRL_PREBAKE
        < RenderPriority.HOVER_FOVEA
        < RenderPriority.SETTLE_LOOKAHEAD
        < RenderPriority.L1_HIRES
    )

    pdf_path = _create_dense_panoramic_pdf(tmp_path / "prio_m19.pdf", n_lines=200)
    pdf_bytes = pdf_path.read_bytes()
    renderer = AsyncPdfViewportRenderer()
    try:
        # 1) Preemption rules while a dummy job is in flight:
        #    CTRL_PREBAKE drops stale HOVER_FOVEA/SETTLE_LOOKAHEAD; INTERACTIVE_VP drops all spec
        dummy = _make_vp_req(pdf_bytes, gen=1, zoom=2.0)
        renderer._qtpdf_in_flight = (
            99999,
            "vp",
            dummy,
            QRectF(0, 0, 100, 100),
            time.perf_counter(),
        )

        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=4.0,
                priority=RenderPriority.SETTLE_LOOKAHEAD,
                speculative=True,
                cache_bucket="vp",
                slot_tag="settle_out",
            )
        )
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=5.0,
                priority=RenderPriority.HOVER_FOVEA,
                speculative=True,
                cache_bucket="fovea",
                slot_tag="hover_near",
            )
        )
        assert renderer.pending_speculative_count() == 2

        # CTRL_PREBAKE preempts HOVER_FOVEA & SETTLE_LOOKAHEAD, keeping ctrl_near + ctrl_far
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=6.0,
                priority=RenderPriority.CTRL_PREBAKE,
                speculative=True,
                cache_bucket="fovea",
                slot_tag="ctrl_near",
                draft=True,  # must be stripped to draft=False
            )
        )
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=12.0,
                priority=RenderPriority.CTRL_PREBAKE,
                speculative=True,
                cache_bucket="fovea",
                slot_tag="ctrl_far",
            )
        )
        tags = [r.slot_tag for r in renderer._qtpdf_spec_queue]
        assert tags == ["ctrl_near", "ctrl_far"]
        assert all(r.draft is False for r in renderer._qtpdf_spec_queue)

        # Slot deduplication replaces existing ctrl_near instead of growing queue
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=6.5,
                priority=RenderPriority.CTRL_PREBAKE,
                speculative=True,
                cache_bucket="fovea",
                slot_tag="ctrl_near",
            )
        )
        assert [r.slot_tag for r in renderer._qtpdf_spec_queue] == ["ctrl_near", "ctrl_far"]
        assert renderer._qtpdf_spec_queue[0].zoom == 6.5

        # INTERACTIVE_VP immediately clears queued speculative work so active zoom never waits
        renderer.submit(_make_vp_req(pdf_bytes, gen=2, zoom=8.0))
        assert renderer.pending_speculative_count() == 0
        assert renderer._qtpdf_pending_vp is not None

        # Clear dummy in-flight gate and test strict end-to-end dispatch order across all tiers:
        # Enqueue L1_HIRES, CTRL_PREBAKE, HOVER_FOVEA, SETTLE_LOOKAHEAD, and INTERACTIVE_VP
        # via real C++ QtPdf dispatch.
        renderer._qtpdf_pending_vp = None
        renderer._qtpdf_in_flight = None

        completed: list[tuple[str, float, str]] = []
        renderer.viewport_ready.connect(
            lambda _g, _dk, _p, z, _r, _im: completed.append(("vp", float(z), "vp"))
        )
        renderer.speculative_ready.connect(
            lambda _g, _dk, _p, z, _r, _im, b: completed.append(("spec", float(z), b))
        )
        renderer.full_page_ready.connect(
            lambda _g, _dk, _p, sc, _im: completed.append(("full", float(sc), "l1"))
        )

        # Hold gate while populating all 4 background tiers so dispatch order is deterministic
        renderer._qtpdf_in_flight = (
            88888,
            "vp",
            dummy,
            QRectF(0, 0, 100, 100),
            time.perf_counter(),
        )
        renderer.submit_full_page(
            FullPageRenderRequest(
                generation=1,
                doc_key="prio_doc",
                pdf_bytes=pdf_bytes,
                doc_path=None,
                source_page_index=0,
                rotation_delta=0,
                page_width_pt=5000.0,
                page_height_pt=1600.0,
                max_dim=512,
                max_pixels=250_000,
            )
        )
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=5.0,
                priority=RenderPriority.CTRL_PREBAKE,
                speculative=True,
                cache_bucket="fovea",
                slot_tag="ctrl_near",
            )
        )
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=7.0,
                priority=RenderPriority.HOVER_FOVEA,
                speculative=True,
                cache_bucket="fovea",
                slot_tag="hover_near",
            )
        )
        renderer.submit_speculative(
            _make_vp_req(
                pdf_bytes,
                zoom=3.0,
                priority=RenderPriority.SETTLE_LOOKAHEAD,
                speculative=True,
                cache_bucket="vp",
                slot_tag="settle_out",
            )
        )
        # Release gate -> must drain strictly: CTRL(5.0) -> HOVER(7.0) -> SETTLE(3.0) -> L1
        renderer._qtpdf_in_flight = None
        renderer._dispatch_next_qtpdf()
        assert _wait_until(qapp, lambda: len(completed) == 4, timeout_s=8.0)
        assert [c[0] for c in completed] == ["spec", "spec", "spec", "full"]
        assert [c[1] for c in completed[:3]] == [5.0, 7.0, 3.0]
        assert [c[2] for c in completed[:3]] == ["fovea", "fovea", "vp"]
        # Speculative jobs MUST NOT pollute _page_render_ms EMA
        assert renderer.page_render_ms("prio_doc", 0) == 0.0
    finally:
        renderer.shutdown()


def test_ctrl_press_instant_fovea_prebake_moire_guard_and_zero_reload_paint(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Ctrl press pre-bakes 2.5x & 5.5x fovea patches, skips idle seam, and paints at 0 ms."""
    pano_pdf = _create_dense_panoramic_pdf(tmp_path / "ctrl_m19.pdf", n_lines=300)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(pano_pdf)
        canvas = tab._canvas
        canvas._hires_idle_timer.stop()
        canvas._pan_hd_timer.stop()
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        renderer = canvas._pdf_renderer
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        # Position at 2.0x (above L1) with cursor over page center
        canvas.set_zoom(2.0)
        canvas.centerOn(2500.0, 800.0)
        qapp.processEvents()
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
        page_item._hires_pixmap = None
        page_item._fovea_cache.clear()
        page_item._fovea_cache_bytes = 0
        gen_before = page_item._generation
        ema_before = renderer.page_render_ms(page_item._doc_key, 0)

        vp_pos = QPointF(canvas.viewport().width() * 0.5, canvas.viewport().height() * 0.5)
        canvas._last_cursor_vp_pos = vp_pos

        spec_submitted: list[ViewportRenderRequest] = []
        orig_spec = renderer.submit_speculative
        renderer.submit_speculative = lambda req: (spec_submitted.append(req), orig_spec(req))  # type: ignore[method-assign]

        # Auto-repeat Key_Control MUST NOT trigger pre-bake
        rep_ev = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Control,
            Qt.KeyboardModifier.ControlModifier,
            "",
            True,
            1,
        )
        canvas.keyPressEvent(rep_ev)
        assert spec_submitted == []

        # Fresh Key_Control press triggers CTRL_PREBAKE for 2.5x (5.0) and 5.5x (11.0)
        ctrl_ev = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Control,
            Qt.KeyboardModifier.ControlModifier,
            "",
            False,
            1,
        )
        canvas.keyPressEvent(ctrl_ev)
        assert len(spec_submitted) == 2
        assert [r.slot_tag for r in spec_submitted] == ["ctrl_near", "ctrl_far"]
        assert all(r.priority == RenderPriority.CTRL_PREBAKE for r in spec_submitted)
        assert all(r.cache_bucket == "fovea" for r in spec_submitted)
        assert abs(spec_submitted[0].zoom - 5.0) < 1e-4
        assert abs(spec_submitted[1].zoom - 11.0) < 1e-4

        assert _wait_until(
            qapp,
            lambda: len(page_item._fovea_cache) >= 2 and not renderer.is_busy(),
            timeout_s=6.0,
        )
        # Speculative completion must NOT bump _generation or pollute EMA
        assert page_item._generation == gen_before
        assert renderer.page_render_ms(page_item._doc_key, 0) == ema_before

        # Verify moire guard: at idle 2.0x, a 5.0x (ratio=2.50 > 2.35) fovea patch is NOT painted
        # over a distinct colored base; the instant zoom reaches 2.4x (ratio=2.08 <= 2.35),
        # the 5.0x fovea patch composites immediately at 0 ms with cache.misses == 0!
        page_item._base_pixmap = QPixmap.fromImage(_solid_img(200, 80, QColor(20, 60, 220)))
        page_item._hd_pixmap = None
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        page_item._fovea_cache.clear()
        page_item._fovea_cache_bytes = 0
        page_item.apply_speculative_patch(
            page_item._doc_key,
            0,
            5.0,
            QRectF(2300.0, 650.0, 400.0, 300.0),
            _solid_img(200, 150, QColor(225, 35, 35)),
            cache_bucket="fovea",
        )

        # Idle 2.0x -> ratio 2.50 > 2.35 -> stays BLUE (no rectangular fovea seam at rest)
        out_idle = QImage(200, 200, QImage.Format.Format_RGB32)
        out_idle.fill(Qt.GlobalColor.white)
        p_idle = QPainter(out_idle)
        p_idle.scale(2.0, 2.0)
        p_idle.translate(-2450.0, -750.0)
        opt_idle = QStyleOptionGraphicsItem()
        opt_idle.exposedRect = QRectF(2450.0, 750.0, 100.0, 100.0)
        page_item.paint(p_idle, opt_idle, None)
        p_idle.end()
        px_idle = QColor.fromRgba(out_idle.pixel(100, 100))
        assert px_idle.blue() > 180 and px_idle.red() < 60

        # Active zoom at 2.4x -> ratio 2.08 <= 2.35 -> paints RED fovea patch at 0 ms & 0 misses!
        misses_before = page_item._cache.misses
        page_item.set_interactive_zooming(True)
        out_zoom = QImage(240, 240, QImage.Format.Format_RGB32)
        out_zoom.fill(Qt.GlobalColor.white)
        p_zoom = QPainter(out_zoom)
        p_zoom.scale(2.4, 2.4)
        p_zoom.translate(-2450.0, -750.0)
        opt_zoom = QStyleOptionGraphicsItem()
        opt_zoom.exposedRect = QRectF(2450.0, 750.0, 100.0, 100.0)
        page_item.paint(p_zoom, opt_zoom, None)
        p_zoom.end()
        px_zoom = QColor.fromRgba(out_zoom.pixel(120, 120))
        assert px_zoom.red() > 200 and px_zoom.blue() < 60
        assert page_item._cache.misses == misses_before
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_hover_dwell_fovea_prebake_and_leave_cancellation(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Mouse dwell over page starts 130 ms hover timer, pre-bakes fovea, and cancels on leave."""
    pano_pdf = _create_dense_panoramic_pdf(tmp_path / "hover_m19.pdf", n_lines=250)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(pano_pdf)
        canvas = tab._canvas
        canvas._hires_idle_timer.stop()
        canvas._pan_hd_timer.stop()
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        renderer = canvas._pdf_renderer
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        canvas.set_zoom(2.0)
        canvas.centerOn(2500.0, 800.0)
        qapp.processEvents()
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
        page_item._hires_pixmap = None
        page_item._fovea_cache.clear()
        page_item._fovea_cache_bytes = 0

        assert canvas._hover_fovea_timer.interval() == 130
        vp_pos = QPointF(canvas.viewport().width() * 0.48, canvas.viewport().height() * 0.52)
        ev_move = QMouseEvent(
            QEvent.Type.MouseMove,
            vp_pos,
            vp_pos,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.mouseMoveEvent(ev_move)
        assert canvas._hover_fovea_timer.isActive()

        # Leave event cancels hover timer & clears cursor pos
        canvas.leaveEvent(QEvent(QEvent.Type.Leave))
        assert not canvas._hover_fovea_timer.isActive()
        assert canvas._last_cursor_vp_pos is None

        # Move back onto page and trigger hover dwell timeout
        canvas.mouseMoveEvent(ev_move)
        assert canvas._hover_fovea_timer.isActive()
        canvas._hover_fovea_timer.stop()

        spec_log: list[ViewportRenderRequest] = []
        orig_spec = renderer.submit_speculative
        renderer.submit_speculative = lambda req: (spec_log.append(req), orig_spec(req))  # type: ignore[method-assign]
        canvas._on_hover_fovea_timeout()
        assert [r.slot_tag for r in spec_log] == ["hover_near", "hover_far"]
        assert all(r.priority == RenderPriority.HOVER_FOVEA for r in spec_log)
        assert _wait_until(
            qapp,
            lambda: len(page_item._fovea_cache) >= 2 and not renderer.is_busy(),
            timeout_s=6.0,
        )

        # Tiny < 6 px jitter must NOT restart hover timer; >= 6 px move MUST restart it
        jitter = QPointF(vp_pos.x() + 2.0, vp_pos.y() + 2.0)
        canvas.mouseMoveEvent(
            QMouseEvent(
                QEvent.Type.MouseMove,
                jitter,
                jitter,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        assert not canvas._hover_fovea_timer.isActive()

        far_pos = QPointF(vp_pos.x() + 25.0, vp_pos.y() + 15.0)
        canvas.mouseMoveEvent(
            QMouseEvent(
                QEvent.Type.MouseMove,
                far_pos,
                far_pos,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        assert canvas._hover_fovea_timer.isActive()
        canvas._hover_fovea_timer.stop()
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_velocity_leapfrog_overshoot_fovea_advance_and_inflight_match(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Rapid zoom-in bursts leapfrog 1.6x/1.95x ahead (or past fovea) & avoid notch churn."""
    pano_pdf = _create_dense_panoramic_pdf(tmp_path / "leap_m19.pdf", n_lines=250)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(pano_pdf)
        canvas = tab._canvas
        canvas._hires_idle_timer.stop()
        canvas._pan_hd_timer.stop()
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        renderer = canvas._pdf_renderer
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        canvas.set_zoom(2.0)
        canvas.centerOn(2500.0, 800.0)
        qapp.processEvents()
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
        page_item._hires_pixmap = None

        vp_pos = QPointF(canvas.viewport().width() * 0.5, canvas.viewport().height() * 0.5)

        def _ctrl_wheel(delta_y: int) -> None:
            we = QWheelEvent(
                vp_pos,
                vp_pos,
                QPoint(0, 0),
                QPoint(0, delta_y),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.ControlModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            canvas.wheelEvent(we)

        # 1) Single notch -> leap_mult == 1.0
        canvas._wheel_in_times.clear()
        _ctrl_wheel(120)
        assert canvas._pending_hd_target is not None
        assert canvas._smooth_target_zoom is not None
        assert abs(canvas._pending_hd_target[0] - canvas._smooth_target_zoom) < 1e-4

        # 2) Second rapid notch within 220 ms -> leap_mult == 1.60
        _ctrl_wheel(120)
        assert canvas._pending_hd_target is not None
        assert canvas._smooth_target_zoom is not None
        assert abs(canvas._pending_hd_target[0] - canvas._smooth_target_zoom * 1.60) < 1e-3

        # 3) Third rapid notch within 220 ms -> leap_mult == 1.95
        _ctrl_wheel(120)
        assert canvas._pending_hd_target is not None
        assert canvas._smooth_target_zoom is not None
        assert abs(canvas._pending_hd_target[0] - canvas._smooth_target_zoom * 1.95) < 1e-3

        # 4) When _fovea_cache already covers target at cursor, leapfrog advances past covered_z
        inv_t, ok = canvas.viewportTransform().inverted()
        assert ok
        anchor_scene = inv_t.map(vp_pos)
        covered_z = canvas._smooth_target_zoom * 2.0
        page_item.apply_speculative_patch(
            page_item._doc_key,
            0,
            covered_z,
            QRectF(anchor_scene.x() - 300.0, anchor_scene.y() - 300.0, 600.0, 600.0),
            _solid_img(200, 200, QColor(240, 240, 240)),
            cache_bucket="fovea",
        )
        _ctrl_wheel(120)
        assert canvas._pending_hd_target is not None
        assert canvas._pending_hd_target[0] >= covered_z * 1.74

        # 5) In-flight leapfrog render covering cursor anchor prevents re-submitting on next notch
        leap_z, leap_rect = canvas._pending_hd_target
        dummy = _make_vp_req(pano_pdf.read_bytes(), gen=99, zoom=leap_z)
        renderer._qtpdf_in_flight = (77777, "vp", dummy, leap_rect, time.perf_counter())
        page_item._inflight_hd_spec = (leap_z, QRectF(leap_rect))

        submits: list[ViewportRenderRequest] = []
        orig_submit = renderer.submit
        renderer.submit = lambda req: (submits.append(req), orig_submit(req))  # type: ignore[method-assign]
        try:
            canvas._dispatch_coalesced_hd()
            assert submits == []
        finally:
            renderer.submit = orig_submit  # type: ignore[method-assign]
            renderer._qtpdf_in_flight = None
            page_item._inflight_hd_spec = None

        # 6) Zoom-out clears _wheel_in_times and never overshoots
        _ctrl_wheel(-120)
        assert len(canvas._wheel_in_times) == 0
        assert canvas._pending_hd_target is not None
        assert canvas._smooth_target_zoom is not None
        assert abs(canvas._pending_hd_target[0] - canvas._smooth_target_zoom) < 1e-4
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_post_settle_bidirectional_lookahead_and_zero_ms_zoom_out(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Settling interactive zoom schedules 2.5x fovea + 0.5x zoom-out ring for 0 ms zoom-out."""
    pano_pdf = _create_dense_panoramic_pdf(tmp_path / "settle_m19.pdf", n_lines=250)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(pano_pdf)
        canvas = tab._canvas
        canvas._hires_idle_timer.stop()
        canvas._pan_hd_timer.stop()
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        renderer = canvas._pdf_renderer
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        canvas.set_zoom(4.0)
        canvas.centerOn(2500.0, 800.0)
        qapp.processEvents()
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
        page_item._hires_pixmap = None
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        page_item._fovea_cache.clear()
        page_item._fovea_cache_bytes = 0

        # Settling starts the 180 ms lookahead timer
        canvas._finish_interactive_zoom()
        assert canvas._settle_lookahead_timer.isActive()
        assert canvas._settle_lookahead_timer.interval() == 180
        canvas._settle_lookahead_timer.stop()

        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

        spec_log: list[ViewportRenderRequest] = []
        orig_spec = renderer.submit_speculative
        renderer.submit_speculative = lambda req: (spec_log.append(req), orig_spec(req))  # type: ignore[method-assign]
        canvas._on_settle_lookahead_timeout()

        assert [r.slot_tag for r in spec_log] == ["settle_in", "settle_out"]
        assert all(r.priority == RenderPriority.SETTLE_LOOKAHEAD for r in spec_log)
        assert abs(spec_log[0].zoom - 10.0) < 1e-4 and spec_log[0].cache_bucket == "fovea"
        assert abs(spec_log[1].zoom - 2.0) < 1e-4 and spec_log[1].cache_bucket == "vp"
        assert _wait_until(
            qapp,
            lambda: len(page_item._fovea_cache) >= 1
            and any(abs(z - 2.0) < 0.05 for z, *_ in page_item._hd_cache.values())
            and not renderer.is_busy(),
            timeout_s=6.0,
        )

        # Zooming out 4.0x -> 2.0x hits the pre-baked settle_out ring in _hd_cache with 0 submits!
        vp_submits: list[ViewportRenderRequest] = []
        orig_submit = renderer.submit
        renderer.submit = lambda req: (vp_submits.append(req), orig_submit(req))  # type: ignore[method-assign]
        try:
            canvas.set_zoom(2.0)
            assert vp_submits == []
        finally:
            renderer.submit = orig_submit  # type: ignore[method-assign]
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_draft_suppression_and_paint_ordering_eliminate_aliased_pop(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Suppress 0.5x draft when res >= 0.45x or EMA < 45 ms; draft never paints over >=0.45x AA."""
    a0_pdf = create_large_format_a0_pdf(tmp_path / "draft_m19.pdf")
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

        page_item._hires_pixmap = None
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        page_item._fovea_cache.clear()
        page_item._fovea_cache_bytes = 0
        page_item._promote_hd(
            1,
            2.0,
            QRectF(0.0, 0.0, 2000.0, 2000.0),
            _solid_img(200, 200, QColor(20, 180, 40)),
        )
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0

        submitted: list[ViewportRenderRequest] = []
        orig_submit = renderer.submit
        renderer.submit = lambda req: (submitted.append(req), orig_submit(req))  # type: ignore[method-assign]
        try:
            page_item.set_interactive_zooming(True)
            vis = QRectF(300.0, 300.0, 400.0, 300.0)

            # Heavy page (EMA=90 ms) with adequate res ratio (2.0 / 4.0 = 0.50 >= 0.45) -> NO draft
            renderer._page_render_ms[(page_item._doc_key, 0)] = 90.0
            submitted.clear()
            page_item.request_hd_viewport(4.0, vis, dpr=1.0)
            assert len(submitted) == 1 and submitted[-1].draft is False
            assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

            # Fast page (EMA=30 ms < 45 ms) even on big jump (2.0 / 8.0 = 0.25 < 0.45) -> NO draft
            page_item._promote_hd(
                page_item._generation + 1,
                2.0,
                QRectF(0.0, 0.0, 2000.0, 2000.0),
                _solid_img(200, 200, QColor(20, 180, 40)),
            )
            page_item._hd_cache.clear()
            page_item._hd_cache_bytes = 0
            renderer._page_render_ms[(page_item._doc_key, 0)] = 30.0
            submitted.clear()
            page_item.request_hd_viewport(8.0, vis, dpr=1.0)
            assert len(submitted) == 1 and submitted[-1].draft is False
            assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)

            # Heavy page (EMA=90 ms >= 45 ms) AND coarse res (2.0 / 8.0 = 0.25 < 0.45) -> draft OK
            page_item._promote_hd(
                page_item._generation + 1,
                2.0,
                QRectF(0.0, 0.0, 2000.0, 2000.0),
                _solid_img(200, 200, QColor(20, 180, 40)),
            )
            page_item._hd_cache.clear()
            page_item._hd_cache_bytes = 0
            renderer._page_render_ms[(page_item._doc_key, 0)] = 90.0
            submitted.clear()
            page_item.request_hd_viewport(8.0, vis, dpr=1.0)
            assert len(submitted) == 1 and submitted[-1].draft is True
            assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
        finally:
            renderer.submit = orig_submit  # type: ignore[method-assign]

        # Paint ordering guard: aliased draft at 4.0x (effective 0.44 * 4.0 = 1.76) MUST NOT
        # paint over an existing crisp 2.0x AA layer (ratio 0.50 >= 0.45)!
        page_item._hd_pixmap = QPixmap.fromImage(_solid_img(200, 200, QColor(20, 185, 45)))
        page_item._hd_rect = QRectF(0.0, 0.0, 800.0, 800.0)
        page_item._hd_zoom = 2.0
        page_item._draft_hd_pixmap = QPixmap.fromImage(_solid_img(200, 200, QColor(235, 30, 30)))
        page_item._draft_hd_rect = QRectF(0.0, 0.0, 800.0, 800.0)
        page_item._draft_hd_zoom = 4.0

        out = QImage(200, 200, QImage.Format.Format_RGB32)
        out.fill(Qt.GlobalColor.white)
        p = QPainter(out)
        p.scale(4.0, 4.0)
        opt = QStyleOptionGraphicsItem()
        opt.exposedRect = QRectF(0.0, 0.0, 50.0, 50.0)
        page_item.paint(p, opt, None)
        p.end()
        px = QColor.fromRgba(out.pixel(100, 100))
        assert px.green() > 160 and px.red() < 60
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_pyramid_ring_retention_invariants_and_clean_teardown(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Verify 48-entry/256MB pyramid cache retention, 0.000 px drift, and clean teardown."""
    assert _MAX_HD_CACHE_ENTRIES + _MAX_FOVEA_CACHE_ENTRIES == 48
    assert _MAX_HD_CACHE_BYTES + _MAX_FOVEA_CACHE_BYTES == 256 * 1024 * 1024

    zoom_src = inspect.getsource(PdfCanvasView.zoom_at)
    assert "blockSignals" not in zoom_src
    assert "setUpdatesEnabled" not in zoom_src

    a0_pdf = create_large_format_a0_pdf(tmp_path / "pyramid_m19.pdf")
    a0_pdf2 = create_large_format_a0_pdf(tmp_path / "pyramid_m19_2.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(a0_pdf)
        canvas = tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        assert hasattr(canvas, "_hd_refine_timer")
        assert hasattr(canvas, "_smooth_zoom_timer")

        # Seed 5 wide zoom-out octave rings in _hd_cache
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        ring_pm = QPixmap.fromImage(_solid_img(64, 64, QColor(230, 230, 230)))
        wide_rings = (0.5, 1.0, 2.0, 4.0, 8.0)
        for z in wide_rings:
            page_item._store_hd_cache(z, QRectF(0.0, 0.0, 1000.0, 1000.0), ring_pm)

        # Flood _fovea_cache with 30 deep patches -> MUST NEVER evict _hd_cache rings
        for i in range(30):
            page_item._store_fovea_cache(
                16.0 + i * 0.5, QRectF(100.0 + i, 100.0, 80.0, 80.0), ring_pm
            )
        assert len(page_item._fovea_cache) == _MAX_FOVEA_CACHE_ENTRIES
        assert page_item._fovea_cache_bytes <= _MAX_FOVEA_CACHE_BYTES
        assert len(page_item._hd_cache) == len(wide_rings)

        # Flood _hd_cache with 30 redundant 16x..30.5x (octave 4) entries ->
        # pyramid eviction MUST preserve all 5 sole lower-octave zoom-out rings!
        for i in range(30):
            page_item._store_hd_cache(
                16.0 + i * 0.4, QRectF(200.0 + i * 5.0, 200.0, 120.0, 120.0), ring_pm
            )
        assert len(page_item._hd_cache) == _MAX_HD_CACHE_ENTRIES
        retained_zooms = {round(z, 2) for z, *_ in page_item._hd_cache.values()}
        for z in wide_rings:
            assert round(z, 2) in retained_zooms, f"Pyramid ring {z}x was evicted!"

        # 0.0000 px cursor anchor drift across rapid multi-level zoom
        canvas.set_zoom(0.5)
        canvas.centerOn(page_item.boundingRect().center())
        qapp.processEvents()
        vp_pos = QPointF(canvas.viewport().width() * 0.39, canvas.viewport().height() * 0.57)
        inv0, ok0 = canvas.viewportTransform().inverted()
        assert ok0
        anchor_scene = inv0.map(vp_pos)
        for z in (0.5, 1.5, 4.0, 12.0, 32.0, 4.0, 1.0):
            canvas.zoom_at(z, vp_pos, interactive=True, anchor_scene=anchor_scene)
            drift = canvas.viewportTransform().map(anchor_scene) - vp_pos
            assert math.hypot(drift.x(), drift.y()) <= 0.01

        # Clean teardown on open_document (set_page), clear_page, and shutdown_renderer
        canvas._hover_fovea_timer.start(5000)
        canvas._settle_lookahead_timer.start(5000)
        canvas._burst_settle_timer.start(5000)
        tab.open_document(a0_pdf2)
        assert not canvas._hover_fovea_timer.isActive()
        assert not canvas._settle_lookahead_timer.isActive()
        assert not canvas._burst_settle_timer.isActive()
        assert page_item._fovea_cache_bytes == 0
        assert len(page_item._fovea_cache) == 0

        new_item = canvas.page_item
        assert isinstance(new_item, TiledPageItem)
        canvas._hover_fovea_timer.start(5000)
        canvas._settle_lookahead_timer.start(5000)
        canvas._burst_settle_timer.start(5000)
        canvas.clear_page()
        assert not canvas._hover_fovea_timer.isActive()
        assert not canvas._settle_lookahead_timer.isActive()
        assert not canvas._burst_settle_timer.isActive()
        assert new_item._fovea_cache_bytes == 0
        assert len(new_item._fovea_cache) == 0
        assert canvas._pdf_renderer.pending_speculative_count() == 0

        canvas._hover_fovea_timer.start(5000)
        canvas._settle_lookahead_timer.start(5000)
        canvas._burst_settle_timer.start(5000)
        canvas.shutdown_renderer()
        assert not canvas._hover_fovea_timer.isActive()
        assert not canvas._settle_lookahead_timer.isActive()
        assert not canvas._burst_settle_timer.isActive()
        assert not canvas._pdf_renderer._thread.isRunning()
        assert len(canvas._pdf_renderer._qtpdf_docs) == 0
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


def test_qtpdf_clipped_viewport_subpixel_alignment_across_zooms_and_rotations(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Clipped QtPdf viewport/fovea renders align to <=0.5 px across 1x..64x and all rotations."""
    _ = qapp
    pdf_path = tmp_path / "align_crosshair.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=5000.0, height=1600.0)
        shape = page.new_shape()
        shape.draw_line((2500.0, 0.0), (2500.0, 1600.0))
        shape.draw_line((0.0, 800.0), (5000.0, 800.0))
        shape.finish(color=(1.0, 0.0, 0.0), width=2.0)
        shape.commit()
        doc.save(pdf_path)

    data = pdf_path.read_bytes()
    renderer = AsyncPdfViewportRenderer()
    try:
        for z, rot_delta, pw, ph, tx, ty in (
            (1.0, 0, 5000.0, 1600.0, 2500.0, 800.0),
            (7.5, 0, 5000.0, 1600.0, 2500.0, 800.0),
            (16.0, 0, 5000.0, 1600.0, 2500.0, 800.0),
            (64.0, 0, 5000.0, 1600.0, 2500.0, 800.0),
            (4.0, 90, 1600.0, 5000.0, 800.0, 2500.0),
            (4.0, 180, 5000.0, 1600.0, 2500.0, 800.0),
            (4.0, 270, 1600.0, 5000.0, 800.0, 2500.0),
        ):
            half = max(5.0, 120.0 / z)
            clip = QRectF(tx - half, ty - half, half * 2.0, half * 2.0)
            res = renderer._worker._render_one(
                ViewportRenderRequest(
                    generation=1,
                    doc_key="align_doc",
                    pdf_bytes=data,
                    doc_path=None,
                    source_page_index=0,
                    rotation_delta=rot_delta,
                    page_width_pt=pw,
                    page_height_pt=ph,
                    zoom=z,
                    dpr=1.25,
                    clip_scene_rect=clip,
                )
            )
            assert res is not None
            actual_rect, img = res
            xs = [
                x
                for x in range(img.width())
                if QColor.fromRgba(img.pixel(x, 2)).red() > 180
                and QColor.fromRgba(img.pixel(x, 2)).green() < 120
            ]
            ys = [
                y
                for y in range(img.height())
                if QColor.fromRgba(img.pixel(2, y)).red() > 180
                and QColor.fromRgba(img.pixel(2, y)).green() < 120
            ]
            assert xs and ys
            got_scene_x = (
                actual_rect.left()
                + (sum(xs) / len(xs) + 0.5) / img.width() * actual_rect.width()
            )
            got_scene_y = (
                actual_rect.top()
                + (sum(ys) / len(ys) + 0.5) / img.height() * actual_rect.height()
            )
            err_x_px = abs(got_scene_x - tx) * z * 1.25
            err_y_px = abs(got_scene_y - ty) * z * 1.25
            assert err_x_px <= 0.5, f"X alignment error {err_x_px:.2f}px at z={z}, rot={rot_delta}"
            assert err_y_px <= 0.5, f"Y alignment error {err_y_px:.2f}px at z={z}, rot={rot_delta}"
    finally:
        renderer.shutdown()


def test_real_paced_burst_preserves_leapfrog_zero_drafts_and_never_downgrades_hd_zoom(
    qapp: QApplication, tmp_path: Path
) -> None:
    """30-35 ms/notch Ctrl+Wheel zoom-in bursts emit 0 aliased drafts & never clobber leapfrog."""
    pano_pdf = _create_dense_panoramic_pdf(tmp_path / "paced_burst_m19.pdf", n_lines=600)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.resize(1280, 800)
        tab.show()
        qapp.processEvents()
        tab.open_document(pano_pdf)
        canvas = tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)
        renderer = canvas._pdf_renderer
        assert _wait_until(
            qapp,
            lambda: page_item._hires_pixmap is not None and not renderer.is_busy(),
            timeout_s=6.0,
        )

        # 1) Direct downgrade-guard check: late lower-zoom frame must NOT downgrade _hd_zoom
        #    while zooming in, yet MUST still populate _hd_cache for zoom-out.
        page_item._hd_cache.clear()
        page_item._hd_cache_bytes = 0
        page_item._applied_generation = 0
        page_item._promote_hd(
            5, 8.44, QRectF(2300.0, 650.0, 400.0, 300.0), _solid_img(200, 150, QColor(20, 200, 40))
        )
        page_item.apply_hd_viewport(
            6,
            page_item._doc_key,
            0,
            5.37,
            QRectF(2200.0, 600.0, 600.0, 400.0),
            _solid_img(200, 150, QColor(200, 40, 20)),
            current_view_zoom=8.27,
        )
        assert page_item._hd_zoom == 8.44
        assert any(abs(z - 5.37) < 0.01 for z, *_ in page_item._hd_cache.values())

        # Genuine zoom-out (current_view_zoom == 5.37) DOES promote 5.37 normally
        page_item.apply_hd_viewport(
            7,
            page_item._doc_key,
            0,
            5.37,
            QRectF(2200.0, 600.0, 600.0, 400.0),
            _solid_img(200, 150, QColor(200, 40, 20)),
            current_view_zoom=5.37,
        )
        assert page_item._hd_zoom == 5.37

        # 2) Real-paced 35 ms/notch 5-notch burst (200% -> 588%) with heavy page EMA (95 ms)
        #    and pre-baked fovea [5.0, 11.0]: mid-burst _finish_interactive_zoom MUST NOT clobber
        #    leapfrog or leak draft=True.
        canvas.set_zoom(2.0)
        canvas.centerOn(2500.0, 800.0)
        qapp.processEvents()
        assert _wait_until(qapp, lambda: not renderer.is_busy(), timeout_s=5.0)
        canvas._pan_hd_timer.stop()
        canvas._settle_lookahead_timer.stop()
        canvas._hover_fovea_timer.stop()
        renderer._page_render_ms[(page_item._doc_key, 0)] = 95.0

        vp_pos = QPointF(canvas.viewport().width() * 0.5, canvas.viewport().height() * 0.5)
        inv0, ok0 = canvas.viewportTransform().inverted()
        assert ok0
        anchor_scene = inv0.map(vp_pos)
        page_item.apply_speculative_patch(
            page_item._doc_key,
            0,
            5.0,
            QRectF(anchor_scene.x() - 120.0, anchor_scene.y() - 90.0, 240.0, 180.0),
            _solid_img(200, 150, QColor(240, 240, 240)),
            cache_bucket="fovea",
        )
        page_item.apply_speculative_patch(
            page_item._doc_key,
            0,
            11.0,
            QRectF(anchor_scene.x() - 50.0, anchor_scene.y() - 50.0, 100.0, 100.0),
            _solid_img(200, 200, QColor(240, 240, 240)),
            cache_bucket="fovea",
        )

        submits: list[tuple[float, bool, bool]] = []
        draft_signals: list[float] = []
        orig_submit = renderer.submit

        def _spy_submit(req: ViewportRenderRequest) -> None:
            submits.append(
                (round(req.zoom, 2), bool(req.draft), bool(page_item._interactive_zooming))
            )
            orig_submit(req)

        renderer.submit = _spy_submit  # type: ignore[method-assign]
        renderer.viewport_draft_ready.connect(
            lambda _g, _dk, _p, z, _r, _im: draft_signals.append(float(z))
        )
        try:
            prev_hd_z = page_item._hd_zoom
            for idx in range(5):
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
                # Pace 35 ms between notches, processing Qt events (so 16 ms smooth ticks finish
                # mid-burst just like real Windows desktop!)
                if idx < 4:
                    step_end = time.perf_counter() + 0.035
                    while time.perf_counter() < step_end:
                        qapp.processEvents()
                        if page_item._hd_zoom > 0.0 and canvas.zoom_factor > prev_hd_z * 0.9:
                            assert page_item._hd_zoom >= prev_hd_z - 1e-4
                            prev_hd_z = max(prev_hd_z, page_item._hd_zoom)
                        time.sleep(0.004)
            # Wait for 55 ms burst settle timer + final settled AA render
            assert _wait_until(
                qapp,
                lambda: not canvas._smooth_zoom_timer.isActive()
                and not canvas._burst_settle_timer.isActive()
                and not renderer.is_busy(),
                timeout_s=6.0,
            )
        finally:
            renderer.submit = orig_submit  # type: ignore[method-assign]

        # Zero aliased drafts submitted or emitted during the entire paced zoom-in burst!
        assert all(not is_draft for _z, is_draft, _inter in submits), f"Leaked draft: {submits}"
        assert draft_signals == []
        # No mid-burst non-leapfrog clobber submits (<= 1 non-interactive final settle)
        settled_submits = [s for s in submits if not s[2]]
        assert len(settled_submits) <= 1, f"Mid-burst settle clobbered leapfrog: {submits}"
        # Total submits stayed lean (<= 5 for 5 notches, never 8+ churn)
        assert len(submits) <= 5, f"Excessive burst submits: {submits}"

        # 3) Explicit end_interactive_zoom() still settles immediately with 0 dead wait
        canvas.begin_interactive_zoom()
        canvas._burst_settle_timer.start(5000)
        canvas.end_interactive_zoom()
        assert not canvas._burst_settle_timer.isActive()
        assert not page_item._interactive_zooming
    finally:
        tab.close_all_documents()
        tab._canvas.shutdown_renderer()
        tab.close()


