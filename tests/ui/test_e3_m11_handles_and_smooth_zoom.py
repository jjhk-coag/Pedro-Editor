"""Regression tests for v0.3.0-m11: zero-hole handles, uniform manipulation, and smooth zoom."""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QImage,
    QKeyEvent,
    QPainter,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsSceneHoverEvent,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
)

from pedro_editor.core.annotations import AnnotationKind, AnnotationSpec
from pedro_editor.core.measure import MeasurementKind, MeasurementSpec, MeasureUnit, Point2D
from pedro_editor.core.redaction import RedactionBox
from pedro_editor.core.stamps import StampKind, StampPlacement, StampPreset, StampSpec
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.viewer.canvas import TiledPageItem
from pedro_editor.ui.viewer.pdf_renderer import AsyncPdfViewportRenderer
from pedro_editor.ui.viewer.transform_handles import (
    HandleRole,
    InteractionCallbacks,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableRedactionItem,
    TransformableStampItem,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _make_scene_mouse_event(
    event_type: QEvent.Type,
    pos: QPointF,
    scene_pos: QPointF,
    *,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
    buttons: Qt.MouseButton = Qt.MouseButton.LeftButton,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QGraphicsSceneMouseEvent:
    ev = QGraphicsSceneMouseEvent(event_type)
    ev.setPos(pos)
    ev.setScenePos(scene_pos)
    ev.setButton(button)
    ev.setButtons(buttons)
    ev.setModifiers(modifiers)
    return ev


def _nudge_toward(pt: QPointF, target: QPointF, dist: float) -> QPointF:
    dx = target.x() - pt.x()
    dy = target.y() - pt.y()
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return pt
    return QPointF(pt.x() + dx / length * dist, pt.y() + dy / length * dist)


def test_all_overlay_handles_have_no_oddeven_hit_test_holes(
    qapp: QApplication,
) -> None:
    """Every handle on all 4 overlay classes must contain its center and inner overlap."""
    _ = qapp
    for zoom in (1.0, 8.0):
        # 1) Horizontal red LINE — exact scenario from user's photo
        line_item = TransformableAnnotationItem(
            1,
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(100.0, 150.0), Point2D(300.0, 150.0)),
                color=(0.9, 0.1, 0.1),
                line_width=2.0,
            ),
        )
        line_item.set_view_zoom(zoom)
        line_item.setSelected(True)
        line_shape = line_item.shape()
        line_center = QPointF(200.0, 150.0)
        for pt in (QPointF(100.0, 150.0), QPointF(300.0, 150.0)):
            assert line_shape.contains(pt), f"LINE handle center hole at zoom={zoom}"
            inner = _nudge_toward(pt, line_center, 2.0 / zoom)
            assert line_shape.contains(inner), f"LINE handle inner hole at zoom={zoom}"
            assert line_item._hit_test_handle(pt) is not None
        assert line_shape.contains(line_item._rotate_handle_pos())

        # Verify clicking dead-center on p0 starts vertex drag (NOT body drag)
        press_ev = _make_scene_mouse_event(
            QEvent.Type.GraphicsSceneMousePress,
            QPointF(100.0, 150.0),
            QPointF(100.0, 150.0),
        )
        line_item.mousePressEvent(press_ev)
        assert line_item._active_vertex == 0
        assert not line_item._dragging_body

        # 2) Other annotation kinds
        annots = [
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ARROW,
                points=(Point2D(50.0, 50.0), Point2D(180.0, 120.0)),
                line_width=2.0,
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.POLYLINE,
                points=(Point2D(40.0, 40.0), Point2D(120.0, 60.0), Point2D(160.0, 140.0)),
                line_width=2.0,
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=60.0,
                y=60.0,
                width=120.0,
                height=80.0,
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ELLIPSE,
                x=60.0,
                y=60.0,
                width=120.0,
                height=80.0,
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.POLYGON,
                x=60.0,
                y=60.0,
                width=120.0,
                height=80.0,
                points=(
                    Point2D(60.0, 60.0),
                    Point2D(180.0, 60.0),
                    Point2D(150.0, 140.0),
                    Point2D(80.0, 140.0),
                ),
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.CLOUD,
                x=60.0,
                y=60.0,
                width=120.0,
                height=80.0,
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=60.0,
                y=60.0,
                width=140.0,
                height=50.0,
                text="Sample",
            ),
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.CALLOUT,
                x=100.0,
                y=60.0,
                width=140.0,
                height=50.0,
                text="Note",
                anchor=Point2D(40.0, 130.0),
            ),
        ]
        for idx, spec in enumerate(annots, start=2):
            item = TransformableAnnotationItem(idx, spec)
            item.set_view_zoom(zoom)
            item.setSelected(True)
            sh = item.shape()
            center = item._box_rect().center()
            if item._is_vertex_editable():
                for p in spec.points:
                    qp = QPointF(p.x, p.y)
                    assert sh.contains(qp), f"{spec.kind} vertex hole at zoom={zoom}"
                    assert sh.contains(_nudge_toward(qp, center, 2.0 / zoom))
                    assert item._hit_test_handle(qp) is not None
            if item._is_box_resizable():
                for name, hp in item._resize_handles().items():
                    assert sh.contains(hp), f"{spec.kind} handle {name} hole at zoom={zoom}"
                    assert sh.contains(_nudge_toward(hp, center, 2.0 / zoom))
                    assert item._hit_test_handle(hp) is not None
            if item._supports_rotation():
                rp = item._rotate_handle_pos()
                assert sh.contains(rp), f"{spec.kind} rotate hole at zoom={zoom}"
                assert item._hit_test_handle(rp) is not None
            if spec.kind is AnnotationKind.CALLOUT and spec.anchor is not None:
                ap = QPointF(spec.anchor.x, spec.anchor.y)
                assert sh.contains(ap)
                assert item._hit_test_handle(ap) is not None

        # 3) Stamp (all 8 resize + rotate)
        stamp_item = TransformableStampItem(
            10,
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(page_number=1, x=80.0, y=80.0, width=140.0, height=56.0),
            ),
        )
        stamp_item.set_view_zoom(zoom)
        stamp_item.setSelected(True)
        st_sh = stamp_item.shape()
        st_center = QPointF(70.0, 28.0)
        for role in HandleRole:
            hc = stamp_item._handle_center(role)
            assert st_sh.contains(hc), f"Stamp handle {role} hole at zoom={zoom}"
            if role is not HandleRole.ROTATE:
                assert st_sh.contains(_nudge_toward(hc, st_center, 2.0 / zoom))
            assert stamp_item._hit_test_handle(hc) is role

        # 4) Measurements (DISTANCE + AREA with 4 edge handles)
        dist_item = SelectableMeasurementItem(
            20,
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80.0, 120.0), Point2D(260.0, 120.0)),
                unit=MeasureUnit.M,
            ),
        )
        dist_item.set_view_zoom(zoom)
        dist_item.setSelected(True)
        d_sh = dist_item.shape()
        d_center = QPointF(170.0, 120.0)
        for p in dist_item.spec.points:
            qp = QPointF(p.x, p.y)
            assert d_sh.contains(qp)
            assert d_sh.contains(_nudge_toward(qp, d_center, 2.0 / zoom))
            assert dist_item._hit_test_handle(qp) is not None
        assert d_sh.contains(dist_item._rotate_handle_pos())

        area_item = SelectableMeasurementItem(
            21,
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.AREA,
                points=(
                    Point2D(60.0, 60.0),
                    Point2D(200.0, 60.0),
                    Point2D(200.0, 180.0),
                    Point2D(60.0, 180.0),
                ),
                unit=MeasureUnit.M,
            ),
        )
        area_item.set_view_zoom(zoom)
        area_item.setSelected(True)
        a_sh = area_item.shape()
        a_center = QPointF(130.0, 120.0)
        for edge in ("n", "e", "s", "w"):
            ep = area_item._edge_handle_pos(edge)
            assert a_sh.contains(ep), f"Area edge handle {edge} hole at zoom={zoom}"
            assert a_sh.contains(_nudge_toward(ep, a_center, 2.0 / zoom))
            assert area_item._hit_test_handle(ep) is not None
        assert a_sh.contains(area_item._rotate_handle_pos())

        # 5) Redaction (all 8 resize handles)
        red_item = TransformableRedactionItem(
            30, RedactionBox(page_number=1, x=70.0, y=90.0, width=150.0, height=60.0)
        )
        red_item.set_view_zoom(zoom)
        red_item.setSelected(True)
        r_sh = red_item.shape()
        r_center = QPointF(145.0, 120.0)
        handles = red_item._resize_handles()
        assert set(handles.keys()) == {"nw", "n", "ne", "e", "se", "s", "sw", "w"}
        for name, hp in handles.items():
            assert r_sh.contains(hp), f"Redaction handle {name} hole at zoom={zoom}"
            assert r_sh.contains(_nudge_toward(hp, r_center, 2.0 / zoom))
            assert red_item._hit_test_handle(hp) == name


def test_uniform_manipulation_escape_cancels_all_object_types_and_group_delta(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Escape cancels drags cleanly across all 4 classes and clears group delta."""
    _ = qapp
    cleared_groups: list[int] = []
    cb = InteractionCallbacks(
        preview_group_delta=lambda *_args: None,
        clear_group_delta=lambda gid: cleared_groups.append(gid),
    )

    stamp = TransformableStampItem(
        1,
        StampSpec(
            kind=StampKind.PRESET,
            preset=StampPreset.APPROVED,
            placement=StampPlacement(page_number=1, x=50.0, y=50.0, width=120.0, height=50.0),
        ),
    )
    meas = SelectableMeasurementItem(
        2,
        MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(50.0, 150.0), Point2D(200.0, 150.0)),
            unit=MeasureUnit.M,
        ),
    )
    annot = TransformableAnnotationItem(
        3,
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(50.0, 220.0), Point2D(220.0, 220.0)),
            color=(0.8, 0.1, 0.1),
        ),
    )
    red = TransformableRedactionItem(
        4, RedactionBox(page_number=1, x=50.0, y=260.0, width=140.0, height=50.0)
    )

    items = [stamp, meas, annot, red]
    for item in items:
        item.set_group_id(7)
        item.set_interaction_callbacks(cb)
        item.setSelected(True)
        item.set_view_zoom(0.05)
        assert item._view_zoom == 0.05

        start = QPointF(100.0, 270.0) if item is red else (
            QPointF(100.0, 220.0) if item is annot else (
                QPointF(100.0, 150.0) if item is meas else QPointF(60.0, 25.0)
            )
        )
        start_scene = item.mapToScene(start)
        item.mousePressEvent(
            _make_scene_mouse_event(QEvent.Type.GraphicsSceneMousePress, start, start_scene)
        )
        item.mouseMoveEvent(
            _make_scene_mouse_event(
                QEvent.Type.GraphicsSceneMouseMove,
                start + QPointF(40.0, 30.0),
                start_scene + QPointF(40.0, 30.0),
            )
        )
        assert item.cancel_active_interaction() is True

    assert cleared_groups == [7, 7, 7, 7]

    # Stamp mouseReleaseEvent must also call clear_group_delta (was previously dead code)
    cleared_groups.clear()
    stamp.set_view_zoom(1.0)
    st_start = QPointF(60.0, 25.0)
    st_scene = stamp.mapToScene(st_start)
    stamp.mousePressEvent(
        _make_scene_mouse_event(QEvent.Type.GraphicsSceneMousePress, st_start, st_scene)
    )
    stamp.mouseMoveEvent(
        _make_scene_mouse_event(
            QEvent.Type.GraphicsSceneMouseMove,
            st_start + QPointF(15.0, 10.0),
            st_scene + QPointF(15.0, 10.0),
        )
    )
    stamp.mouseReleaseEvent(
        _make_scene_mouse_event(
            QEvent.Type.GraphicsSceneMouseRelease,
            st_start + QPointF(15.0, 10.0),
            st_scene + QPointF(15.0, 10.0),
            buttons=Qt.MouseButton.NoButton,
        )
    )
    assert cleared_groups == [7]

    # Redaction supports hover cursor + Shift aspect-ratio lock on corner resize
    red.set_view_zoom(1.0)
    se = red._resize_handles()["se"]
    hov_ev = QGraphicsSceneHoverEvent(QEvent.Type.GraphicsSceneHoverMove)
    hov_ev.setPos(se)
    hov_ev.setScenePos(se)
    red.hoverMoveEvent(hov_ev)
    assert red.cursor().shape() == Qt.CursorShape.SizeFDiagCursor
    assert red._hovered_handle == "se"
    init_ratio = red.spec.width / red.spec.height
    red.mousePressEvent(_make_scene_mouse_event(QEvent.Type.GraphicsSceneMousePress, se, se))
    red.mouseMoveEvent(
        _make_scene_mouse_event(
            QEvent.Type.GraphicsSceneMouseMove,
            se + QPointF(70.0, 5.0),
            se + QPointF(70.0, 5.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs((red.spec.width / red.spec.height) - init_ratio) < 0.05
    red.cancel_active_interaction()

    # MainWindow has zero ambiguous Escape shortcuts
    pdf_path = create_multipage_pdf(tmp_path / "esc.pdf", num_pages=1)
    win = MainWindow()
    try:
        win._viewer_tab.open_document(pdf_path)
        win._on_escape_backstage()
        esc_shortcuts = [
            sc
            for sc in win.findChildren(object)
            if type(sc).__name__ == "QShortcut" and sc.key().toString() == "Esc"
        ]
        assert len(esc_shortcuts) == 1
        # Standalone ViewerTab keyPressEvent handles Escape cleanly too
        ke = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        win._viewer_tab.keyPressEvent(ke)
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_smooth_zoom_zero_partial_overwrite_zero_drift_and_predicted_hd_rect(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Smooth zoom uses raster viewport, never shrinks HD in paint(), and pins anchor."""
    pdf_path = create_large_format_a0_pdf(tmp_path / "smooth_m11.pdf")
    win = MainWindow()
    try:
        win.resize(1100, 760)
        win._viewer_tab.open_document(pdf_path)
        qapp.processEvents()
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # 1) Glitch-free native raster viewport (no QOpenGLWidget)
        assert type(canvas.viewport()).__name__ != "QOpenGLWidget"

        # 2) TiledPageItem.paint() with tiny exposedRect MUST NOT request HD viewport
        req_calls: list[tuple[float, QRectF, float]] = []
        orig_req = page_item.request_hd_viewport

        def spy_req(target_zoom: float, visible_rect: QRectF, *, dpr: float = 1.0) -> None:
            req_calls.append((target_zoom, QRectF(visible_rect), dpr))
            orig_req(target_zoom, visible_rect, dpr=dpr)

        page_item.request_hd_viewport = spy_req  # type: ignore[method-assign]
        full_img = QImage(400, 300, QImage.Format.Format_RGB32)
        full_img.fill(Qt.GlobalColor.white)
        page_item._hd_pixmap = QPixmap.fromImage(full_img)
        page_item._hd_rect = QRectF(0.0, 0.0, 1000.0, 750.0)
        page_item._hd_zoom = 1.0
        page_item.set_interactive_zooming(False)

        target_img = QImage(100, 100, QImage.Format.Format_ARGB32)
        painter = QPainter(target_img)
        opt = QStyleOptionGraphicsItem()
        opt.exposedRect = QRectF(50.0, 50.0, 40.0, 40.0)
        page_item.paint(painter, opt, None)
        painter.end()
        assert req_calls == []
        assert page_item._hd_rect == QRectF(0.0, 0.0, 1000.0, 750.0)

        # 3) Multi-tick Ctrl+Wheel zoom pins anchor_scene with minimal drift & predicted rect
        canvas.set_zoom(0.5)
        canvas.centerOn(page_item.boundingRect().center())
        qapp.processEvents()
        req_calls.clear()

        vp_pos = QPointF(canvas.viewport().width() * 0.45, canvas.viewport().height() * 0.42)
        inv_t, ok = canvas.viewportTransform().inverted()
        assert ok
        anchor_scene_before = inv_t.map(vp_pos)

        for _ in range(4):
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

        assert canvas._hd_request_timer.isActive()
        canvas._dispatch_coalesced_hd()
        assert len(req_calls) == 1, "coalesced HD timer should submit one predicted request"
        assert not canvas._hd_refine_timer.isActive()

        for _ in range(25):
            if not canvas._smooth_zoom_timer.isActive():
                break
            canvas._on_smooth_zoom_tick()
            assert (
                not canvas._hd_refine_timer.isActive()
                or not canvas._smooth_zoom_timer.isActive()
            )

        inv_after, ok_after = canvas.viewportTransform().inverted()
        assert ok_after
        anchor_scene_after = inv_after.map(vp_pos)
        drift_vp = canvas.viewportTransform().map(anchor_scene_before) - vp_pos
        assert abs(drift_vp.x()) <= 2.5 and abs(drift_vp.y()) <= 2.5
        assert abs(anchor_scene_after.x() - anchor_scene_before.x()) <= 2.5 / canvas.zoom_factor
        assert abs(anchor_scene_after.y() - anchor_scene_before.y()) <= 2.5 / canvas.zoom_factor

        # 4) AsyncPdfViewportRenderer works at dpr=1.5 and extreme 64.0 zoom
        renderer = AsyncPdfViewportRenderer()
        try:
            pdf_bytes = pdf_path.read_bytes()
            from pedro_editor.ui.viewer.pdf_renderer import ViewportRenderRequest

            out_hi = renderer._worker._render_one(
                ViewportRenderRequest(
                    generation=1,
                    doc_key="dpr_test",
                    pdf_bytes=pdf_bytes,
                    doc_path=None,
                    source_page_index=0,
                    rotation_delta=0,
                    page_width_pt=float(page_item.boundingRect().width()),
                    page_height_pt=float(page_item.boundingRect().height()),
                    zoom=1.0,
                    dpr=1.5,
                    clip_scene_rect=QRectF(0.0, 0.0, 200.0, 200.0),
                )
            )
            assert out_hi is not None
            _, img_hi = out_hi
            assert img_hi.width() >= 290

            out_ext = renderer._worker._render_one(
                ViewportRenderRequest(
                    generation=2,
                    doc_key="dpr_test",
                    pdf_bytes=pdf_bytes,
                    doc_path=None,
                    source_page_index=0,
                    rotation_delta=0,
                    page_width_pt=float(page_item.boundingRect().width()),
                    page_height_pt=float(page_item.boundingRect().height()),
                    zoom=64.0,
                    dpr=1.0,
                    clip_scene_rect=QRectF(10.0, 10.0, 20.0, 20.0),
                )
            )
            assert out_ext is not None
            _, img_ext = out_ext
            assert not img_ext.isNull()
        finally:
            renderer.shutdown()
    finally:
        win._viewer_tab.close_all_documents()
        win.close()
