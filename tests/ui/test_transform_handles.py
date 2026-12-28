"""Unit tests for transform handle math helpers and selectable overlay items."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsSceneMouseEvent

from pedro_editor.core.measure import (
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.core.stamps import StampKind, StampPlacement, StampPreset, StampSpec
from pedro_editor.ui.viewer.transform_handles import (
    HandleRole,
    SelectableMeasurementItem,
    TransformableStampItem,
    compute_resized_local_rect,
    rotate_points_around_center,
    snap_rotation_angle,
    translate_points,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _make_stamp_spec(
    *,
    x: float = 100.0,
    y: float = 100.0,
    width: float = 160.0,
    height: float = 80.0,
    rotation: float = 0.0,
) -> StampSpec:
    return StampSpec(
        kind=StampKind.PRESET,
        preset=StampPreset.APPROVED,
        placement=StampPlacement(
            page_number=1,
            x=x,
            y=y,
            width=width,
            height=height,
            rotation=rotation,
            opacity=0.85,
        ),
        include_date=True,
        date_str="2026-12-28",
    )


def _make_measurement_spec(kind: MeasurementKind = MeasurementKind.DISTANCE) -> MeasurementSpec:
    if kind is MeasurementKind.DISTANCE:
        pts = (Point2D(10.0, 20.0), Point2D(110.0, 20.0))
    elif kind is MeasurementKind.POLYLINE:
        pts = (Point2D(10.0, 20.0), Point2D(60.0, 50.0), Point2D(110.0, 20.0))
    else:
        pts = (Point2D(10.0, 10.0), Point2D(110.0, 10.0), Point2D(110.0, 90.0), Point2D(10.0, 90.0))
    return MeasurementSpec(
        page_number=1,
        kind=kind,
        points=pts,
        unit=MeasureUnit.M,
        calibration=ScaleCalibration.from_ratio(1.0),
    )


@pytest.mark.parametrize(
    ("angle", "shift_held", "expected"),
    [
        (0.0, False, 0.0),
        (190.0, False, -170.0),
        (-180.0, False, 180.0),
        (180.0, False, 180.0),
        (14.0, True, 0.0),
        (16.0, True, 30.0),
        (-44.0, True, -30.0),
        (-179.0, True, 180.0),
        (375.0, True, 0.0),
    ],
)
def test_snap_rotation_angle(angle: float, shift_held: bool, expected: float) -> None:
    actual = snap_rotation_angle(angle, shift_held=shift_held, step_deg=30.0)
    assert actual == pytest.approx(expected)


def test_compute_resized_local_rect_all_handles_unconstrained() -> None:
    w0, h0 = 100.0, 50.0

    # NW anchors SE (100, 50)
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.NW, -20.0, -10.0, keep_aspect=False
    )
    assert (ox, oy, nw, nh) == pytest.approx((-20.0, -10.0, 120.0, 60.0))
    assert ox + nw == pytest.approx(w0)
    assert oy + nh == pytest.approx(h0)

    # N anchors bottom (y=50)
    ox, oy, nw, nh = compute_resized_local_rect(w0, h0, HandleRole.N, 99.0, 10.0, keep_aspect=False)
    assert (ox, oy, nw, nh) == pytest.approx((0.0, 10.0, 100.0, 40.0))

    # NE anchors SW (0, 50)
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.NE, 25.0, -15.0, keep_aspect=False
    )
    assert (ox, oy, nw, nh) == pytest.approx((0.0, -15.0, 125.0, 65.0))

    # E anchors left (x=0)
    ox, oy, nw, nh = compute_resized_local_rect(w0, h0, HandleRole.E, 30.0, 99.0, keep_aspect=False)
    assert (ox, oy, nw, nh) == pytest.approx((0.0, 0.0, 130.0, 50.0))

    # SE anchors NW (0, 0)
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.SE, 40.0, 20.0, keep_aspect=False
    )
    assert (ox, oy, nw, nh) == pytest.approx((0.0, 0.0, 140.0, 70.0))

    # S anchors top (y=0)
    ox, oy, nw, nh = compute_resized_local_rect(w0, h0, HandleRole.S, 99.0, 25.0, keep_aspect=False)
    assert (ox, oy, nw, nh) == pytest.approx((0.0, 0.0, 100.0, 75.0))

    # SW anchors NE (100, 0)
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.SW, -10.0, 15.0, keep_aspect=False
    )
    assert (ox, oy, nw, nh) == pytest.approx((-10.0, 0.0, 110.0, 65.0))

    # W anchors right (x=100)
    ox, oy, nw, nh = compute_resized_local_rect(w0, h0, HandleRole.W, 20.0, 99.0, keep_aspect=False)
    assert (ox, oy, nw, nh) == pytest.approx((20.0, 0.0, 80.0, 50.0))


def test_compute_resized_local_rect_min_clamp_and_aspect_lock() -> None:
    w0, h0 = 100.0, 50.0  # aspect 2:1

    # Min clamp on NW keeps SE anchored
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.NW, 200.0, 200.0, keep_aspect=False, min_w=16.0, min_h=12.0
    )
    assert (nw, nh) == pytest.approx((16.0, 12.0))
    assert ox + nw == pytest.approx(w0)
    assert oy + nh == pytest.approx(h0)

    # Corner aspect lock preserves 2:1 ratio and anchors opposite corner
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.SE, 50.0, 5.0, keep_aspect=True
    )
    assert (ox, oy) == pytest.approx((0.0, 0.0))
    assert nw / nh == pytest.approx(2.0)
    assert nw == pytest.approx(150.0)
    assert nh == pytest.approx(75.0)

    # Edge handle aspect lock centers orthogonal growth
    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.N, 0.0, -20.0, keep_aspect=True
    )
    assert nh == pytest.approx(70.0)
    assert nw == pytest.approx(140.0)
    assert ox == pytest.approx(-20.0)  # centered symmetrically
    assert oy + nh == pytest.approx(h0)

    ox, oy, nw, nh = compute_resized_local_rect(
        w0, h0, HandleRole.E, 40.0, 0.0, keep_aspect=True
    )
    assert nw == pytest.approx(140.0)
    assert nh == pytest.approx(70.0)
    assert ox == pytest.approx(0.0)
    assert oy == pytest.approx(-10.0)  # centered symmetrically


def test_transformable_stamp_item_update_and_double_click() -> None:
    _ensure_qapp()
    scene = QGraphicsScene()
    spec = _make_stamp_spec()
    item = TransformableStampItem(uid=7, spec=spec)
    scene.addItem(item)

    assert item.uid == 7
    assert item.pos() == QPointF(100.0, 100.0)
    assert item.rotation() == pytest.approx(0.0)

    # Update geometry without re-rendering pixmap
    old_pixmap_key = item._pixmap.cacheKey()
    moved_spec = replace(
        spec,
        placement=replace(
            spec.placement, x=140.0, y=180.0, width=200.0, height=100.0, rotation=45.0
        ),
    )
    item.update_spec(moved_spec)
    assert item._pixmap.cacheKey() == old_pixmap_key
    assert item.pos() == QPointF(140.0, 180.0)
    assert item.rotation() == pytest.approx(45.0)
    assert item.boundingRect().width() > 200.0

    # Double-click emits edit_requested("stamp", 7)
    received: list[tuple[str, int]] = []
    item.edit_requested.connect(lambda kind, uid: received.append((kind, uid)))
    evt = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseDoubleClick)
    evt.setButton(Qt.MouseButton.LeftButton)
    item.mouseDoubleClickEvent(evt)
    assert received == [("stamp", 7)]


@pytest.mark.parametrize(
    "kind",
    [MeasurementKind.DISTANCE, MeasurementKind.POLYLINE, MeasurementKind.AREA],
)
def test_selectable_measurement_item_update_shape_and_double_click(kind: MeasurementKind) -> None:
    _ensure_qapp()
    scene = QGraphicsScene()
    spec = _make_measurement_spec(kind)
    item = SelectableMeasurementItem(uid=42, spec=spec)
    scene.addItem(item)

    assert item.uid == 42
    assert not item.shape().isEmpty()
    assert item.boundingRect().width() > 0.0

    # Update spec with label override and different color
    updated = replace(spec, label_override="Custom 99.0 m", color=(0.1, 0.5, 0.9))
    item.update_spec(updated)
    assert item.spec.label_override == "Custom 99.0 m"

    received: list[tuple[str, int]] = []
    item.edit_requested.connect(lambda k, u: received.append((k, u)))
    evt = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseDoubleClick)
    evt.setButton(Qt.MouseButton.LeftButton)
    item.mouseDoubleClickEvent(evt)
    assert received == [("measurement", 42)]


def test_translate_and_rotate_points_helpers() -> None:
    pts = (Point2D(0.0, 0.0), Point2D(10.0, 0.0))
    moved = translate_points(pts, 5.0, -3.0)
    assert moved == (Point2D(5.0, -3.0), Point2D(15.0, -3.0))

    rotated_90 = rotate_points_around_center(pts, 5.0, 0.0, 90.0)
    assert rotated_90[0].x == pytest.approx(5.0)
    assert rotated_90[0].y == pytest.approx(-5.0)
    assert rotated_90[1].x == pytest.approx(5.0)
    assert rotated_90[1].y == pytest.approx(5.0)

    snapped_angle = snap_rotation_angle(31.0, shift_held=True, step_deg=30.0)
    assert snapped_angle == pytest.approx(30.0)


def test_stamp_zoom_compensated_handles_and_selection_shape() -> None:
    _ensure_qapp()
    scene = QGraphicsScene()
    item = TransformableStampItem(uid=11, spec=_make_stamp_spec())
    scene.addItem(item)

    rect_z1 = item.boundingRect()
    item.set_view_zoom(0.25)
    rect_z_low = item.boundingRect()
    assert rect_z_low.width() > rect_z1.width()
    assert rect_z_low.height() > rect_z1.height()

    rot_pt = item._handle_center(HandleRole.ROTATE)
    assert item.shape().contains(rot_pt) is False
    item.setSelected(True)
    assert item.shape().contains(rot_pt) is True


def test_measurement_item_body_vertex_and_rotate_drags() -> None:
    _ensure_qapp()
    scene = QGraphicsScene()
    spec = _make_measurement_spec(MeasurementKind.DISTANCE)
    item = SelectableMeasurementItem(uid=9, spec=spec)
    scene.addItem(item)
    emitted: list[tuple[int, MeasurementSpec]] = []
    item.spec_changed.connect(lambda uid, updated: emitted.append((uid, updated)))

    # Body drag moves both endpoints
    press = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    press.setButton(Qt.MouseButton.LeftButton)
    press.setPos(QPointF(60.0, 20.0))
    press.setScenePos(QPointF(60.0, 20.0))
    item.mousePressEvent(press)

    move = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    move.setScenePos(QPointF(80.0, 50.0))
    item.mouseMoveEvent(move)

    release = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseRelease)
    release.setButton(Qt.MouseButton.LeftButton)
    release.setScenePos(QPointF(80.0, 50.0))
    item.mouseReleaseEvent(release)

    assert len(emitted) == 1
    assert emitted[-1][0] == 9
    assert emitted[-1][1].points[0].x == pytest.approx(30.0)
    assert emitted[-1][1].points[0].y == pytest.approx(50.0)
    assert emitted[-1][1].points[1].x == pytest.approx(130.0)
    assert emitted[-1][1].points[1].y == pytest.approx(50.0)

    # Vertex drag updates endpoint and label length
    item.setSelected(True)
    v1_pos = QPointF(130.0, 50.0)
    press_v = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    press_v.setButton(Qt.MouseButton.LeftButton)
    press_v.setPos(v1_pos)
    press_v.setScenePos(v1_pos)
    item.mousePressEvent(press_v)

    move_v = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    move_v.setScenePos(QPointF(230.0, 50.0))
    item.mouseMoveEvent(move_v)

    release_v = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseRelease)
    release_v.setButton(Qt.MouseButton.LeftButton)
    release_v.setScenePos(QPointF(230.0, 50.0))
    item.mouseReleaseEvent(release_v)

    assert len(emitted) == 2
    assert emitted[-1][1].points[1].x == pytest.approx(230.0)

    # Rotate handle drag with Shift snaps to 30-degree steps
    rot_pt = item._rotate_handle_pos()
    center = item._geom_rect.center()
    press_r = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    press_r.setButton(Qt.MouseButton.LeftButton)
    press_r.setPos(rot_pt)
    press_r.setScenePos(rot_pt)
    item.mousePressEvent(press_r)

    # Move handle directly to the right of center (90 deg clockwise)
    move_r = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    move_r.setModifiers(Qt.KeyboardModifier.ShiftModifier)
    move_r.setScenePos(QPointF(center.x() + 50.0, center.y()))
    item.mouseMoveEvent(move_r)

    release_r = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseRelease)
    release_r.setButton(Qt.MouseButton.LeftButton)
    release_r.setScenePos(QPointF(center.x() + 50.0, center.y()))
    item.mouseReleaseEvent(release_r)

    assert len(emitted) == 3
    p0, p1 = emitted[-1][1].points
    assert p0.x == pytest.approx(center.x(), abs=1e-4)
    assert p1.x == pytest.approx(center.x(), abs=1e-4)
    assert abs(p1.y - p0.y) == pytest.approx(200.0, abs=1e-4)


def test_oriented_segment_outline_at_45_degrees() -> None:
    from pedro_editor.ui.viewer.transform_handles import oriented_segment_outline

    p0 = Point2D(0.0, 0.0)
    p1 = Point2D(100.0, 100.0)
    half_w = 5.0
    corners = oriented_segment_outline(p0, p1, half_w)
    assert len(corners) == 4

    # Shoelace area of oriented corridor = length * (2 * half_w) = sqrt(2)*100 * 10 = ~1414
    # vs axis-aligned bounding box area = 100 * 100 = 10000
    area = 0.5 * abs(
        sum(
            corners[i].x * corners[(i + 1) % 4].y - corners[(i + 1) % 4].x * corners[i].y
            for i in range(4)
        )
    )
    assert area == pytest.approx((20000.0**0.5) * 10.0, rel=1e-3)
    assert area < 10000.0 * 0.2
