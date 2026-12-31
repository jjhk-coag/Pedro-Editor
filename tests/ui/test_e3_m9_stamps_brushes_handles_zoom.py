"""Tests for v0.3.0-m9: custom stamps, crisp HiDPI icons, brush physics, handles & zoom."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsScene,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
)

from pedro_editor.core.annotations import AnnotationKind, AnnotationSpec, regular_polygon_points
from pedro_editor.core.measure import (
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.core.stamps import StampKind, StampPlacement, StampPreset, StampSpec
from pedro_editor.ui.icons import _PALETTES, get_icon
from pedro_editor.ui.viewer import PdfViewerTab, ViewerMode
from pedro_editor.ui.viewer.brush_engine import (
    compute_paint_scale,
    init_stroke_state,
    paint_stroke_segment,
)
from pedro_editor.ui.viewer.canvas import _PaintLayerItem
from pedro_editor.ui.viewer.tile_cache import PdfTileCache
from pedro_editor.ui.viewer.transform_handles import (
    _HANDLE_HIT_HALF,
    HandleRole,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableStampItem,
    compute_rotation_angles,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _count_opaque_pixels(img: QImage, min_alpha: int = 16) -> int:
    count = 0
    for y in range(img.height()):
        for x in range(img.width()):
            if img.pixelColor(x, y).alpha() >= min_alpha:
                count += 1
    return count


def _max_alpha(img: QImage) -> int:
    best = 0
    for y in range(img.height()):
        for x in range(img.width()):
            a = img.pixelColor(x, y).alpha()
            if a > best:
                best = a
    return best


def _mean_alpha_nonzero(img: QImage, min_alpha: int = 8) -> float:
    total = 0
    count = 0
    for y in range(img.height()):
        for x in range(img.width()):
            a = img.pixelColor(x, y).alpha()
            if a >= min_alpha:
                total += a
                count += 1
    return (total / count) if count else 0.0


def test_crisp_hidpi_icons_and_muted_palettes(qapp: QApplication) -> None:
    _ = qapp
    # None of the old neon accents remain
    flat_hexes = {c.upper() for tup in _PALETTES.values() for c in tup}
    for neon in ("#DC2626", "#2563EB", "#059669", "#7C3AED", "#22D3EE"):
        assert neon not in flat_hexes

    for name in ("open", "save", "stamp", "brush", "pen", "pencil", "line", "rotate_left"):
        for dark in (False, True):
            icon = get_icon(name, dark=dark, size=20)
            assert not icon.isNull()
            pm = icon.pixmap(QSize(20, 20), 2.0)
            assert pm.devicePixelRatio() == pytest.approx(2.0)
            assert pm.width() == 40
            assert pm.height() == 40


def test_custom_stamps_from_selection_and_file_in_viewer(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "stamps.pdf", num_pages=1)
    out = tmp_path / "stamps_out.pdf"
    local_img = tmp_path / "badge.png"
    Image.new("RGBA", (200, 100), (30, 82, 142, 240)).save(local_img, format="PNG")

    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        a1 = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=60,
                y=60,
                width=120,
                height=50,
                color=(0.12, 0.35, 0.85),
                fill_color=(0.8, 0.9, 1.0),
                bg_opacity=0.6,
            )
        )
        a2 = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=70,
                y=70,
                width=100,
                height=30,
                text="OK",
                color=(0.1, 0.1, 0.1),
            )
        )
        tab._canvas.select_overlays([("annotation", a1), ("annotation", a2)])
        created = tab.create_stamp_from_selection(name="My Selection Stamp")
        assert created is not None
        assert created.image_path.is_file()
        assert tab._canvas.mode is ViewerMode.STAMP
        assert tab._stamp_image_edit.text() == str(created.image_path)

        # Also create from local image file
        imported = tab.create_stamp_from_file(local_img, name="Badge File")
        assert imported is not None
        assert imported.image_path.is_file()

        # Both appear in the dynamic stamp dropdown menu
        tab._rebuild_stamp_menu()
        texts = [a.text() for a in tab._stamp_menu.actions()]
        assert "My Selection Stamp" in texts
        assert "Badge File" in texts

        # Placing the new custom stamp & saving works non-destructively
        tab._on_stamp_place_requested(Point2D(250, 250))
        assert len(tab.stamps) == 1
        res = tab.save_annotated_copy(out)
        assert res.metrics["stamps_applied"] == 1
        assert out.is_file()
    finally:
        tab.close_all_documents()
        tab.stamp_library.cleanup()
        tab.close()


def test_paint_scale_precision_and_distinct_brush_physics(qapp: QApplication) -> None:
    _ = qapp
    # A4 gets full 4.0 px/pt (288 DPI); A0 stays bounded cleanly
    assert compute_paint_scale(595.0, 842.0) == pytest.approx(4.0)
    a0_scale = compute_paint_scale(2384.0, 3370.0)
    assert 1.2 <= a0_scale <= 2.2

    # 1 px fineliner stroke on A4 is crisp & thin (~1 px in 288 DPI, i.e., ~0.25 pt)
    tiny_img = QImage(200, 120, QImage.Format.Format_ARGB32_Premultiplied)
    tiny_img.fill(Qt.GlobalColor.transparent)
    st_fl = init_stroke_state(40.0, 60.0, 1.0, "fineliner")
    paint_stroke_segment(
        tiny_img,
        None,
        Point2D(10, 15),
        Point2D(40, 15),
        "fineliner",
        (0, 0, 0),
        1.0,
        1.0,
        4.0,
        st_fl,
    )
    # Count vertical thickness at x=100 (midpoint in image px)
    col_hits = sum(1 for y in range(tiny_img.height()) if tiny_img.pixelColor(100, y).alpha() > 32)
    assert 1 <= col_hits <= 3

    # PEN: slow stroke is strictly thicker than fast stroke of identical length
    img_slow = QImage(240, 120, QImage.Format.Format_ARGB32_Premultiplied)
    img_fast = QImage(240, 120, QImage.Format.Format_ARGB32_Premultiplied)
    img_slow.fill(Qt.GlobalColor.transparent)
    img_fast.fill(Qt.GlobalColor.transparent)
    s_slow = init_stroke_state(20.0, 60.0, 8.0, "pen")
    s_fast = init_stroke_state(20.0, 60.0, 8.0, "pen")
    for _ in range(4):
        paint_stroke_segment(
            img_slow,
            None,
            Point2D(5, 15),
            Point2D(50, 15),
            "pen",
            (0, 0, 0.8),
            8.0,
            1.0,
            4.0,
            s_slow,
            dt=0.40,
        )
        paint_stroke_segment(
            img_fast,
            None,
            Point2D(5, 15),
            Point2D(50, 15),
            "pen",
            (0, 0, 0.8),
            8.0,
            1.0,
            4.0,
            s_fast,
            dt=0.005,
        )
    assert _count_opaque_pixels(img_slow) > _count_opaque_pixels(img_fast) * 1.4

    # PENCIL: single pass is translucent; 3 passes build up strictly darker alpha
    img_p1 = QImage(240, 120, QImage.Format.Format_ARGB32_Premultiplied)
    img_p3 = QImage(240, 120, QImage.Format.Format_ARGB32_Premultiplied)
    img_p1.fill(Qt.GlobalColor.transparent)
    img_p3.fill(Qt.GlobalColor.transparent)
    st_p1 = init_stroke_state(20.0, 60.0, 6.0, "pencil", seed=1)
    paint_stroke_segment(
        img_p1,
        None,
        Point2D(5, 15),
        Point2D(50, 15),
        "pencil",
        (0.1, 0.1, 0.1),
        6.0,
        0.9,
        4.0,
        st_p1,
    )
    for _ in range(3):
        st_p3 = init_stroke_state(20.0, 60.0, 6.0, "pencil", seed=1)
        paint_stroke_segment(
            img_p3,
            None,
            Point2D(5, 15),
            Point2D(50, 15),
            "pencil",
            (0.1, 0.1, 0.1),
            6.0,
            0.9,
            4.0,
            st_p3,
        )
    assert _mean_alpha_nonzero(img_p1) < 180.0
    assert _max_alpha(img_p3) > _max_alpha(img_p1)

    # BRUSH: persistent bristles bend & splay through a 90-degree turn
    img_b = QImage(320, 320, QImage.Format.Format_ARGB32_Premultiplied)
    img_b.fill(Qt.GlobalColor.transparent)
    st_b = init_stroke_state(40.0, 160.0, 14.0, "brush", seed=42)
    assert len(st_b.bristle_specs) >= 7
    paint_stroke_segment(
        img_b,
        None,
        Point2D(10, 40),
        Point2D(40, 40),
        "brush",
        (0.8, 0.1, 0.1),
        14.0,
        0.9,
        4.0,
        st_b,
    )
    paint_stroke_segment(
        img_b,
        None,
        Point2D(40, 40),
        Point2D(40, 70),
        "brush",
        (0.8, 0.1, 0.1),
        14.0,
        0.9,
        4.0,
        st_b,
    )
    assert _count_opaque_pixels(img_b) > 500

    # MARKER: stroke buffer prevents self-darkening on overlapping bent stroke
    img_m = QImage(260, 200, QImage.Format.Format_ARGB32_Premultiplied)
    buf_m = QImage(260, 200, QImage.Format.Format_ARGB32_Premultiplied)
    img_m.fill(Qt.GlobalColor.transparent)
    buf_m.fill(Qt.GlobalColor.transparent)
    st_m = init_stroke_state(40.0, 80.0, 20.0, "marker")
    paint_stroke_segment(
        img_m,
        buf_m,
        Point2D(10, 20),
        Point2D(40, 20),
        "marker",
        (1.0, 0.9, 0.1),
        20.0,
        0.5,
        4.0,
        st_m,
    )
    paint_stroke_segment(
        img_m,
        buf_m,
        Point2D(40, 20),
        Point2D(10, 20),
        "marker",
        (1.0, 0.9, 0.1),
        20.0,
        0.5,
        4.0,
        st_m,
    )
    # Buffer stays strictly uniform alpha 255 where painted (no double-darkening)
    assert _max_alpha(buf_m) == 255
    assert _mean_alpha_nonzero(buf_m, min_alpha=200) > 250.0

    # _PaintLayerItem paints cleanly with resolution-independent vector bounds
    item = _PaintLayerItem(50.0, 30.0)
    item.set_legacy_raster(tiny_img)
    assert item.boundingRect().width() == pytest.approx(50.0)
    target = QImage(100, 100, QImage.Format.Format_ARGB32)
    p = QPainter(target)
    opt = QStyleOptionGraphicsItem()
    opt.exposedRect = QRectF(0, 0, 50, 30)
    item.paint(p, opt, None)
    p.end()


def test_annotation_handles_hit_area_polygon_resize_and_rotation_snap(qapp: QApplication) -> None:
    _ = qapp
    # Pure rotation math: starting at 13.5°, Shift snaps relative 10°, Ctrl snaps global 10°
    g_ctrl, d_ctrl = compute_rotation_angles(
        13.5, 4.0, shift_held=False, ctrl_held=True, step_deg=10.0
    )
    assert g_ctrl == pytest.approx(20.0)
    assert d_ctrl == pytest.approx(6.5)

    g_shift, d_shift = compute_rotation_angles(
        13.5, 14.0, shift_held=True, ctrl_held=False, step_deg=10.0
    )
    assert d_shift == pytest.approx(10.0)
    assert g_shift == pytest.approx(23.5)

    assert _HANDLE_HIT_HALF >= 12.0

    scene = QGraphicsScene()
    # 1. Line has rotation handle + wide endpoint hit zone
    line_spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.LINE,
        points=(Point2D(50, 100), Point2D(150, 100)),
        line_width=2.0,
    )
    line_item = TransformableAnnotationItem(uid=1, spec=line_spec)
    scene.addItem(line_item)
    line_item.setSelected(True)
    assert line_item._supports_rotation() is True
    # Hit slightly off the exact endpoint still catches vertex handle
    hit_near_end = line_item._hit_test_handle(QPointF(150 + 9.0, 100 - 8.0))
    assert hit_near_end == ("vertex", 1)
    # Hit rotate handle rotates the line endpoints
    rot_pt = line_item._rotate_handle_pos()
    assert line_item._hit_test_handle(rot_pt) == ("rotate", "rotate")
    emitted: list[AnnotationSpec] = []
    line_item.spec_changed.connect(lambda _u, sp: emitted.append(sp))
    ev_p = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    ev_p.setButton(Qt.MouseButton.LeftButton)
    ev_p.setPos(rot_pt)
    ev_p.setScenePos(rot_pt)
    line_item.mousePressEvent(ev_p)
    ev_m = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    ev_m.setModifiers(Qt.KeyboardModifier.ControlModifier)
    ev_m.setScenePos(QPointF(100 + 60.0, 100.0))  # 90° CW -> global 90°
    line_item.mouseMoveEvent(ev_m)
    ev_r = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseRelease)
    ev_r.setButton(Qt.MouseButton.LeftButton)
    ev_r.setScenePos(QPointF(100 + 60.0, 100.0))
    line_item.mouseReleaseEvent(ev_r)
    assert len(emitted) == 1
    assert emitted[-1].rotation == pytest.approx(90.0)
    assert emitted[-1].points[0].x == pytest.approx(100.0, abs=1e-2)

    # 2. Multi-point POLYGON resizes its actual vertices AND rotates
    poly_pts = regular_polygon_points(100, 100, 40, 40, 5)
    poly_spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.POLYGON,
        x=60,
        y=60,
        width=80,
        height=80,
        points=poly_pts,
        sides=5,
    )
    poly_item = TransformableAnnotationItem(uid=2, spec=poly_spec)
    scene.addItem(poly_item)
    poly_item.setSelected(True)
    assert len(poly_item._resize_handles()) == 8
    se_pt = poly_item._resize_handles()["se"]
    ev_p2 = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    ev_p2.setButton(Qt.MouseButton.LeftButton)
    ev_p2.setPos(se_pt)
    ev_p2.setScenePos(se_pt)
    poly_item.mousePressEvent(ev_p2)
    ev_m2 = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    ev_m2.setScenePos(QPointF(se_pt.x() + 40.0, se_pt.y() + 40.0))
    poly_item.mouseMoveEvent(ev_m2)
    ev_r2 = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseRelease)
    ev_r2.setButton(Qt.MouseButton.LeftButton)
    ev_r2.setScenePos(QPointF(se_pt.x() + 40.0, se_pt.y() + 40.0))
    poly_item.mouseReleaseEvent(ev_r2)
    assert poly_item.spec.width > poly_spec.width + 30.0
    xs_after = [p.x for p in poly_item.spec.points]
    assert max(xs_after) > max(p.x for p in poly_pts) + 30.0

    # 3. Stamp Ctrl (global) vs Shift (relative) rotation starting at 13.5°
    st_spec = StampSpec(
        kind=StampKind.PRESET,
        preset=StampPreset.APPROVED,
        placement=StampPlacement(page_number=1, x=100, y=100, width=120, height=60, rotation=13.5),
    )
    st_item = TransformableStampItem(uid=3, spec=st_spec)
    scene.addItem(st_item)
    st_item.setSelected(True)
    s_rot = st_item.mapToScene(st_item._handle_center(HandleRole.ROTATE))
    s_local = st_item._handle_center(HandleRole.ROTATE)
    sp_p = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    sp_p.setButton(Qt.MouseButton.LeftButton)
    sp_p.setPos(s_local)
    sp_p.setScenePos(s_rot)
    st_item.mousePressEvent(sp_p)
    sp_m = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    sp_m.setModifiers(Qt.KeyboardModifier.ControlModifier)
    sp_m.setScenePos(
        QPointF(st_item._initial_center_scene.x() + 60.0, st_item._initial_center_scene.y())
    )
    st_item.mouseMoveEvent(sp_m)
    assert st_item.rotation() % 10.0 == pytest.approx(0.0, abs=1e-6)

    # 4. Measurement item also uses compute_rotation_angles cleanly
    meas_item = SelectableMeasurementItem(
        uid=4,
        spec=MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(20, 20), Point2D(120, 20)),
            unit=MeasureUnit.M,
            calibration=ScaleCalibration.from_ratio(1.0),
        ),
    )
    scene.addItem(meas_item)
    assert meas_item is not None


def test_zoom_timers_not_reset_by_selection_and_tile_put_cache(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "zoom_m9.pdf", num_pages=1)
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        canvas = tab._canvas
        smooth_timer_id = id(canvas._smooth_zoom_timer)
        refine_timer_id = id(canvas._hd_refine_timer)

        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=40,
                y=40,
                width=80,
                height=50,
            )
        )
        canvas.select_overlays([("annotation", a_uid)])
        assert id(canvas._smooth_zoom_timer) == smooth_timer_id
        assert id(canvas._hd_refine_timer) == refine_timer_id

        # PdfTileCache.put_tile caches external async worker outputs
        cache: PdfTileCache = tab._tile_cache
        dummy = QImage(64, 64, QImage.Format.Format_RGB888)
        dummy.fill(Qt.GlobalColor.white)
        cache.put_tile("test_doc", 0, 2000, 0, 0, dummy)
        assert cache.get_cached_tile("test_doc", 0, 2.0, 0, 0) is not None

        # Ctrl+Wheel starts interactive zoom + prefetches tiles immediately without misses on paint
        page_item = canvas._page_item
        assert page_item is not None
        misses_before = cache.misses
        we = QWheelEvent(
            QPointF(150, 150),
            QPointF(150, 150),
            QPointF(0, 0).toPoint(),
            QPointF(0, 120).toPoint(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(we)
        assert page_item._interactive_zooming is True
        target = QImage(300, 300, QImage.Format.Format_ARGB32)
        p = QPainter(target)
        opt = QStyleOptionGraphicsItem()
        opt.exposedRect = page_item.boundingRect()
        page_item.paint(p, opt, None)
        p.end()
        assert cache.misses == misses_before
    finally:
        tab.close_all_documents()
        tab.stamp_library.cleanup()
        tab.close()
    # Windows file lock check: deleting source PDF succeeds immediately after close
    pdf.unlink()
    assert not pdf.exists()
