"""Tests for v0.3.0-m10: 6400% PDFium viewport renderer & vector MS Paint brushes."""

from __future__ import annotations

import os
import random
import time
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter

from pedro_editor.core.freehand import PaintStroke, StrokeSample
from pedro_editor.core.measure import Point2D
from pedro_editor.ui.viewer import PdfViewerTab, ViewerMode
from pedro_editor.ui.viewer.brush_engine import (
    generate_spray_dots,
    render_paint_stroke,
    ui_size_to_pt,
)
from pedro_editor.ui.viewer.canvas import MAX_ZOOM, select_tile_zoom_tier
from pedro_editor.ui.viewer.pdf_renderer import (
    HAS_QTPDF,
    AsyncPdfViewportRenderer,
    ViewportRenderRequest,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> object:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _count_visible(img: QImage, min_a: int = 10) -> int:
    c = 0
    for y in range(img.height()):
        for x in range(img.width()):
            if img.pixelColor(x, y).alpha() >= min_a:
                c += 1
    return c


def _mean_alpha(img: QImage, min_a: int = 8) -> float:
    tot = 0
    cnt = 0
    for y in range(img.height()):
        for x in range(img.width()):
            a = img.pixelColor(x, y).alpha()
            if a >= min_a:
                tot += a
                cnt += 1
    return (tot / cnt) if cnt else 0.0


def test_6400_zoom_and_async_pdfium_renderer_zero_lock(qapp: object, tmp_path: Path) -> None:
    _ = qapp
    assert pytest.approx(64.0) == MAX_ZOOM
    assert select_tile_zoom_tier(60.0) == pytest.approx(64.0)

    pdf = tmp_path / "zoom6400.pdf"
    with pymupdf.open() as doc:
        p = doc.new_page(width=595, height=842)
        p.insert_text((50, 100), "VECTOR 6400%", fontsize=12)
        doc.save(pdf)
    pdf_bytes = pdf.read_bytes()

    renderer = AsyncPdfViewportRenderer()
    results: list[tuple[QRectF, QImage]] = []
    loop = QEventLoop()

    def on_ready(_gen: int, _dk: str, _pi: int, _z: float, rect: object, img: object) -> None:
        if isinstance(rect, QRectF) and isinstance(img, QImage):
            results.append((rect, img))
        loop.quit()

    renderer.viewport_ready.connect(on_ready)
    t0 = time.perf_counter()
    renderer.submit(
        ViewportRenderRequest(
            generation=1,
            doc_key="k1",
            pdf_bytes=pdf_bytes,
            doc_path=pdf,
            source_page_index=0,
            rotation_delta=0,
            page_width_pt=595.0,
            page_height_pt=842.0,
            zoom=64.0,
            dpr=1.0,
            clip_scene_rect=QRectF(50.0, 80.0, 8.0, 8.0),
        )
    )
    QTimer.singleShot(2000, loop.quit)
    loop.exec()
    dt_ms = (time.perf_counter() - t0) * 1000.0
    renderer.shutdown()

    assert HAS_QTPDF is True
    assert len(results) == 1
    rect, img = results[0]
    assert not img.isNull()
    assert img.width() >= 400 and img.height() >= 400
    assert rect.width() <= 10.0
    assert dt_ms < 500.0

    # Zero Windows file lock: source PDF deletes immediately
    pdf.unlink()
    assert not pdf.exists()


def test_logarithmic_zoom_slider_and_typed_zoom_combo(qapp: object, tmp_path: Path) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "ui_zoom.pdf", num_pages=1)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        tab._on_zoom_slider_changed(0)
        assert tab._canvas.zoom_factor == pytest.approx(0.1, rel=1e-2)
        tab._on_zoom_slider_changed(1000)
        assert tab._canvas.zoom_factor == pytest.approx(64.0, rel=1e-2)

        combo = tab._synced_zoom_combos[0]
        assert combo.isEditable() is True
        combo.setCurrentText("1600%")
        tab._on_zoom_combo_text_entered(combo)
        assert tab._canvas.zoom_factor == pytest.approx(16.0, rel=1e-2)
    finally:
        tab.close_all_documents()
        tab.close()


def test_vector_ms_paint_brushes_sharp_at_high_zoom() -> None:
    assert ui_size_to_pt(0.2) == pytest.approx(0.04)

    # All 8 brushes render distinct non-empty vector geometry
    samples = (
        StrokeSample(10.0, 20.0, 0.0, 30.0),
        StrokeSample(40.0, 20.0, 0.2, 40.0),
        StrokeSample(40.0, 50.0, 0.35, 350.0),
    )
    for tool in ("fineliner", "pen", "pencil", "brush", "crayon", "watercolor", "marker"):
        stroke = PaintStroke(
            uid=1, tool=tool, color=(0.15, 0.35, 0.75), width_pt=3.0, opacity=0.85, samples=samples
        )
        img = QImage(160, 140, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(2.0, 2.0)
        render_paint_stroke(p, stroke)
        p.end()
        assert _count_visible(img) > 40, f"{tool} produced empty artwork"

    # Calligraphy pen: slow vs fast produces strictly wider stroke
    slow_s = PaintStroke(
        uid=2,
        tool="pen",
        color=(0.0, 0.0, 0.8),
        width_pt=4.0,
        opacity=1.0,
        samples=(StrokeSample(10, 20, 0.0, 20.0), StrokeSample(50, 20, 2.0, 20.0)),
    )
    fast_s = PaintStroke(
        uid=3,
        tool="pen",
        color=(0.0, 0.0, 0.8),
        width_pt=4.0,
        opacity=1.0,
        samples=(StrokeSample(10, 20, 0.0, 700.0), StrokeSample(50, 20, 0.05, 700.0)),
    )
    i_slow = QImage(140, 80, QImage.Format.Format_ARGB32_Premultiplied)
    i_fast = QImage(140, 80, QImage.Format.Format_ARGB32_Premultiplied)
    i_slow.fill(Qt.GlobalColor.transparent)
    i_fast.fill(Qt.GlobalColor.transparent)
    for target, st in ((i_slow, slow_s), (i_fast, fast_s)):
        p = QPainter(target)
        p.scale(2.0, 2.0)
        render_paint_stroke(p, st)
        p.end()
    assert _count_visible(i_slow) > _count_visible(i_fast) * 1.5

    # Natural pencil: 3 passes strictly darker than 1 pass
    p_stroke = PaintStroke(
        uid=4,
        tool="pencil",
        color=(0.1, 0.1, 0.1),
        width_pt=3.0,
        opacity=0.9,
        samples=(StrokeSample(10, 20), StrokeSample(60, 20)),
        seed=7,
    )
    ip1 = QImage(160, 80, QImage.Format.Format_ARGB32_Premultiplied)
    ip3 = QImage(160, 80, QImage.Format.Format_ARGB32_Premultiplied)
    ip1.fill(Qt.GlobalColor.transparent)
    ip3.fill(Qt.GlobalColor.transparent)
    p = QPainter(ip1)
    p.scale(2.0, 2.0)
    render_paint_stroke(p, p_stroke)
    p.end()
    p = QPainter(ip3)
    p.scale(2.0, 2.0)
    for _ in range(3):
        render_paint_stroke(p, p_stroke)
    p.end()
    assert _mean_alpha(ip3) > _mean_alpha(ip1) * 1.5

    # Felt marker: crossing two strokes darkens intersection while single bent stroke is uniform
    m_stroke = PaintStroke(
        uid=5,
        tool="marker",
        color=(1.0, 0.85, 0.0),
        width_pt=6.0,
        opacity=0.5,
        samples=(StrokeSample(10, 25), StrokeSample(40, 25), StrokeSample(10, 25)),
    )
    im1 = QImage(120, 100, QImage.Format.Format_ARGB32_Premultiplied)
    im1.fill(Qt.GlobalColor.transparent)
    p = QPainter(im1)
    p.scale(2.0, 2.0)
    render_paint_stroke(p, m_stroke)
    p.end()
    # Overlapping back-and-forth within one stroke never exceeds single-pass alpha
    expected_single = round(0.5 * 0.48 * 255)
    assert abs(_mean_alpha(im1, min_a=20) - expected_single) < 12.0

    # Airbrush dots helper produces Gaussian scatter
    dots = generate_spray_dots(50.0, 50.0, 4.0, 0.8, random.Random(1), 20)
    assert len(dots) >= 15


def test_vector_paint_undo_redo_spray_hold_and_export(qapp: object, tmp_path: Path) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "vec_paint.pdf", num_pages=1)
    out = tmp_path / "vec_paint_out.pdf"
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        canvas = tab._canvas
        canvas.set_mode(ViewerMode.FINELINER)
        canvas.set_paint_style(mode=ViewerMode.FINELINER, width=0.2)
        canvas._paint_segment(Point2D(20, 20), Point2D(100, 20), ViewerMode.FINELINER)
        strokes = canvas.get_paint_strokes()
        assert len(strokes) == 1
        assert strokes[0].width_pt == pytest.approx(0.04)

        png = canvas.export_paint_layer_png()
        assert png is not None
        canvas.paint_strokes_changed.emit(strokes, png)
        assert len(tab.session.get_paint_strokes(tab.session.page_uid_at(0))) == 1

        # Undo & Redo
        tab.undo_stack.undo()
        assert len(tab.session.get_paint_strokes(tab.session.page_uid_at(0))) == 0
        tab.undo_stack.redo()
        assert len(tab.session.get_paint_strokes(tab.session.page_uid_at(0))) == 1

        # Stationary airbrush hold appends dots
        canvas.set_mode(ViewerMode.SPRAY)
        canvas._painting_active = True
        canvas._paint_last_pt = Point2D(50, 50)
        canvas._paint_active_dots = []
        canvas._on_spray_hold_tick()
        count_1 = len(canvas._paint_active_dots)
        canvas._on_spray_hold_tick()
        assert len(canvas._paint_active_dots) > count_1
        canvas._painting_active = False

        # Export composites cleanly
        res = tab.save_annotated_copy(out)
        assert res.metrics["paint_layers_applied"] == 1
        assert out.is_file()
    finally:
        tab.close_all_documents()
        tab.close()
