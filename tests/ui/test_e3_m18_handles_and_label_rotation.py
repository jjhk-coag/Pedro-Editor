"""Tests for v0.3.0-m18: semi-transparent outward-offset handles and label rotation."""

from __future__ import annotations

import ast
import math
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsScene,
    QGraphicsSceneHoverEvent,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
)

import pedro_editor.core as core_pkg
from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    FlattenConfig,
    FlattenMode,
    InvalidInputError,
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationStatus,
    Point2D,
    RedactionBox,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    apply_annotations,
    apply_measurements,
    flatten_pdf,
)
from pedro_editor.core.measure import effective_label_rotation_deg
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.viewer.canvas import ViewerMode
from pedro_editor.ui.viewer.transform_handles import (
    _HANDLE_HALF,
    _HANDLE_OUTSET,
    _LABEL_ROTATE_HIT_RADIUS,
    _ROTATE_HIT_RADIUS,
    HandleRole,
    InteractionCallbacks,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableRedactionItem,
    TransformableStampItem,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _scene_mouse_ev(
    etype: QEvent.Type,
    pos: QPointF,
    scene_pos: QPointF | None = None,
    *,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
    buttons: Qt.MouseButton = Qt.MouseButton.LeftButton,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QGraphicsSceneMouseEvent:
    ev = QGraphicsSceneMouseEvent(etype)
    ev.setPos(pos)
    ev.setScenePos(pos if scene_pos is None else scene_pos)
    ev.setButton(button)
    ev.setButtons(buttons)
    ev.setModifiers(modifiers)
    return ev


def _create_blank_pdf(path: Path, width: float = 520.0, height: float = 420.0) -> Path:
    doc = pymupdf.open()
    doc.new_page(width=width, height=height)
    doc.save(path)
    doc.close()
    return path


def _render_clip_rgb(
    pdf_path: Path,
    *,
    clip: tuple[float, float, float, float] | None = None,
    dpi: int = 120,
) -> np.ndarray:
    with pymupdf.open(pdf_path) as doc:
        page = doc[0]
        clip_rect = pymupdf.Rect(*clip) if clip is not None else None
        pix = page.get_pixmap(dpi=dpi, clip=clip_rect, alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()


def _render_item_on_backdrop(
    item: (
        TransformableStampItem
        | TransformableAnnotationItem
        | SelectableMeasurementItem
        | TransformableRedactionItem
    ),
    backdrop: QColor,
    *,
    width: int = 400,
    height: int = 320,
    translate: tuple[float, float] = (0.0, 0.0),
) -> QImage:
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(backdrop)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if translate != (0.0, 0.0):
        painter.translate(translate[0], translate[1])
    item.paint(painter, QStyleOptionGraphicsItem(), None)
    painter.end()
    return img


def _count_non_white(img: QImage, rect: QRectF) -> int:
    x0 = max(0, int(math.floor(rect.left())))
    y0 = max(0, int(math.floor(rect.top())))
    x1 = min(img.width(), int(math.ceil(rect.right())))
    y1 = min(img.height(), int(math.ceil(rect.bottom())))
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = img.pixelColor(x, y)
            if c.red() < 250 or c.green() < 250 or c.blue() < 250:
                count += 1
    return count


def test_zero_qt_imports_in_core_modules() -> None:
    """Core measure and annotations modules must remain strictly Qt-free."""
    core_dir = Path(core_pkg.__file__).resolve().parent
    for fname in ("measure.py", "annotations.py"):
        tree = ast.parse((core_dir / fname).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("PySide6", "PyQt"))
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("PySide6", "PyQt"))


def test_label_style_rotation_validation_and_effective_angle() -> None:
    """LabelStyle.rotation validates [-180, 180] and combines cleanly with align_with_line."""
    default = LabelStyle()
    assert default.rotation == pytest.approx(0.0)

    for valid in (-180.0, -90, -12.5, 0, 45.25, 180.0):
        st = LabelStyle(rotation=valid)
        assert isinstance(st.rotation, float)
        assert st.rotation == pytest.approx(float(valid))

    for invalid in (
        -180.01,
        180.01,
        360.0,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        False,
        "45",
    ):
        with pytest.raises(InvalidInputError):
            LabelStyle(rotation=invalid)  # type: ignore[arg-type]

    assert effective_label_rotation_deg(
        LabelStyle(align_with_line=False, rotation=35.0), 20.0
    ) == pytest.approx(35.0)
    assert effective_label_rotation_deg(
        LabelStyle(align_with_line=True, rotation=15.0), 30.0
    ) == pytest.approx(45.0)
    # 150° segment folds upright to -30°, then +20° user rotation => -10°.
    assert effective_label_rotation_deg(
        LabelStyle(align_with_line=True, rotation=20.0), 150.0
    ) == pytest.approx(-10.0)
    assert effective_label_rotation_deg(
        LabelStyle(align_with_line=False, rotation=180.0), 0.0
    ) == pytest.approx(180.0)
    assert effective_label_rotation_deg(
        LabelStyle(align_with_line=False, rotation=-180.0), 0.0
    ) == pytest.approx(-180.0)


def test_semi_transparent_outward_offset_handles_across_all_4_overlay_classes(
    qapp: QApplication,
) -> None:
    """All 4 overlay classes render semi-transparent outward handles with clear border/center."""
    _ = qapp
    backdrop = QColor(20, 140, 40, 255)

    # 1) TransformableStampItem: outward offset + semi-transparent normal vs hover + corner hit
    stamp = TransformableStampItem(
        uid=1,
        spec=StampSpec(
            kind=StampKind.PRESET,
            preset=StampPreset.APPROVED,
            placement=StampPlacement(page_number=1, x=80.0, y=80.0, width=140.0, height=60.0),
        ),
    )
    stamp.setSelected(True)
    for zoom in (1.0, 2.0):
        stamp.set_view_zoom(zoom)
        inv = 1.0 / zoom
        se_hc = stamp._handle_center(HandleRole.SE)
        assert se_hc.x() == pytest.approx(140.0 + _HANDLE_OUTSET * inv)
        assert se_hc.y() == pytest.approx(60.0 + _HANDLE_OUTSET * inv)
        e_hc = stamp._handle_center(HandleRole.E)
        assert e_hc.x() == pytest.approx(140.0 + _HANDLE_OUTSET * inv)
        assert e_hc.y() == pytest.approx(30.0)
        # Outward handle square edge leaves >= 0.4 px clear gap from exact box edge
        assert (e_hc.x() - _HANDLE_HALF * inv) > 140.0
        # Both outward handle and exact border corner hit HandleRole.SE and sit inside shape()
        exact_se = QPointF(140.0, 60.0)
        assert stamp._hit_test_handle(se_hc) is HandleRole.SE
        assert stamp._hit_test_handle(exact_se) is HandleRole.SE
        assert stamp.shape().contains(se_hc)
        assert stamp.shape().contains(exact_se)

    stamp.set_view_zoom(1.0)
    ox, oy = 60.0, 60.0
    img_rest = _render_item_on_backdrop(stamp, backdrop, translate=(ox, oy))
    se_px = stamp._handle_center(HandleRole.SE)
    c_rest = img_rest.pixelColor(round(ox + se_px.x()), round(oy + se_px.y()))
    # Semi-transparent white (~115/255) over green (20, 140, 40) -> red ~126 (neither 20 nor 255)
    assert 85 <= c_rest.red() <= 170
    assert c_rest.green() > c_rest.red()

    stamp._hovered_handle = HandleRole.SE
    img_hov = _render_item_on_backdrop(stamp, backdrop, translate=(ox, oy))
    c_hov = img_hov.pixelColor(round(ox + se_px.x()), round(oy + se_px.y()))
    # Hover fill (~165/255 light blue) blends higher blue than rest fill (~115/255)
    assert c_hov.blue() > c_rest.blue() + 20
    assert c_hov.blue() < 245

    # 2) TransformableAnnotationItem: box handles (including rotated) + clear-center vertex ring
    rect_ann = TransformableAnnotationItem(
        uid=2,
        spec=AnnotationSpec(
            page_number=1, kind=AnnotationKind.RECT, x=80.0, y=80.0, width=120.0, height=70.0
        ),
    )
    rect_ann.setSelected(True)
    handles = rect_ann._resize_handles()
    assert handles["nw"].x() == pytest.approx(80.0 - _HANDLE_OUTSET)
    assert handles["nw"].y() == pytest.approx(80.0 - _HANDLE_OUTSET)
    assert handles["se"].x() == pytest.approx(200.0 + _HANDLE_OUTSET)
    assert handles["se"].y() == pytest.approx(150.0 + _HANDLE_OUTSET)
    assert rect_ann._hit_test_handle(QPointF(200.0, 150.0)) == ("resize", "se")
    assert rect_ann._hit_test_handle(handles["se"]) == ("resize", "se")
    assert rect_ann.shape().contains(handles["se"])
    assert rect_ann.shape().contains(QPointF(200.0, 150.0))

    ann_rest = _render_item_on_backdrop(rect_ann, backdrop)
    ac_rest = ann_rest.pixelColor(round(handles["se"].x()), round(handles["se"].y()))
    assert 85 <= ac_rest.red() <= 170
    rect_ann._hovered_handle = "se"
    ann_hov = _render_item_on_backdrop(rect_ann, backdrop)
    ac_hov = ann_hov.pixelColor(round(handles["se"].x()), round(handles["se"].y()))
    assert ac_hov.blue() > ac_rest.blue() + 20

    # Rotated RECT also keeps outward handles hit-testable at both outward & corner anchors
    rot_rect = TransformableAnnotationItem(
        uid=3,
        spec=AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.RECT,
            x=100.0,
            y=100.0,
            width=100.0,
            height=60.0,
            rotation=35.0,
        ),
    )
    rot_rect.setSelected(True)
    rot_handles = rot_rect._resize_handles()
    rot_anchors = rot_rect._resize_handle_anchors()
    for name in ("nw", "n", "ne", "e", "se", "s", "sw", "w"):
        assert rot_rect._hit_test_handle(rot_handles[name]) == ("resize", name)
        assert rot_rect._hit_test_handle(rot_anchors[name]) == ("resize", name)
        assert rot_rect.shape().contains(rot_handles[name])
        assert rot_rect.shape().contains(rot_anchors[name])

    # LINE vertex handle: semi-transparent square ring with clear unobstructed center
    line_ann = TransformableAnnotationItem(
        uid=4,
        spec=AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(80.0, 140.0), Point2D(260.0, 140.0)),
            color=(0.0, 0.0, 0.0),
            line_width=1.0,
        ),
    )
    line_ann.setSelected(True)
    line_img = _render_item_on_backdrop(line_ann, backdrop)
    # 3.5 px above vertex (inside ring frame) is semi-transparent blended white over green
    ring_c = line_img.pixelColor(80, 136)
    assert 70 <= ring_c.red() <= 190
    # Exact center pixel is NOT solid opaque white (clear center window shows underlying ink/bg)
    center_c = line_img.pixelColor(80, 140)
    assert center_c.red() < 120

    # 3) SelectableMeasurementItem: clear-center vertex ring + outward semi-transparent AREA diamond
    area_meas = SelectableMeasurementItem(
        uid=5,
        spec=MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.AREA,
            points=(
                Point2D(80.0, 80.0),
                Point2D(220.0, 80.0),
                Point2D(220.0, 180.0),
                Point2D(80.0, 180.0),
            ),
            unit=MeasureUnit.M,
        ),
    )
    area_meas.setSelected(True)
    ep_e = area_meas._edge_handle_pos("e")
    assert ep_e.x() == pytest.approx(220.0 + _HANDLE_OUTSET)
    assert ep_e.y() == pytest.approx(130.0)
    assert (ep_e.x() - _HANDLE_HALF) > 220.0
    assert area_meas._hit_test_handle(ep_e) == ("edge", 1)
    assert area_meas._hit_test_handle(QPointF(220.0, 130.0)) == ("edge", 1)
    assert area_meas.shape().contains(ep_e)
    assert area_meas.shape().contains(QPointF(220.0, 130.0))

    area_img = _render_item_on_backdrop(area_meas, backdrop)
    dia_c = area_img.pixelColor(round(ep_e.x()), round(ep_e.y()))
    assert 80 <= dia_c.red() <= 170
    # Vertex ring frame blends semi-transparently
    v_ring_c = area_img.pixelColor(80, 76)
    assert 70 <= v_ring_c.red() <= 190

    # 4) TransformableRedactionItem: outward offset + semi-transparent normal & hover + snap
    red = TransformableRedactionItem(
        uid=6, spec=RedactionBox(page_number=1, x=80.0, y=80.0, width=120.0, height=60.0)
    )
    red.setSelected(True)
    r_handles = red._resize_handles()
    assert r_handles["e"].x() == pytest.approx(200.0 + _HANDLE_OUTSET)
    assert red._hit_test_handle(r_handles["e"]) == "e"
    assert red._hit_test_handle(QPointF(200.0, 110.0)) == "e"
    assert red.shape().contains(r_handles["e"])
    assert red.shape().contains(QPointF(200.0, 110.0))

    red_rest = _render_item_on_backdrop(red, backdrop)
    rc_rest = red_rest.pixelColor(round(r_handles["se"].x()), round(r_handles["se"].y()))
    assert 85 <= rc_rest.red() <= 170
    red._hovered_handle = "se"
    red_hov = _render_item_on_backdrop(red, backdrop)
    rc_hov = red_hov.pixelColor(round(r_handles["se"].x()), round(r_handles["se"].y()))
    assert rc_hov.red() > rc_rest.red() + 25
    assert rc_hov.red() < 245

    # Outward handle Shift resize snap achieves 0.000 pt gap just like border-click resize
    neighbor = QRectF(250.0, 80.0, 80.0, 60.0)
    red.set_interaction_callbacks(InteractionCallbacks(get_other_rects=lambda *_a: [neighbor]))
    e_out = r_handles["e"]
    red.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, e_out))
    red.mouseMoveEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            e_out + QPointF(46.0, 0.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs(red.scene_content_rect().right() - neighbor.left()) < 1e-6


def test_canvas_label_rotation_rendering_bounds_and_non_overlapping_handles(
    qapp: QApplication,
) -> None:
    """Canvas renders effective label rotation, keeps accurate bounds, and clears main rotate."""
    _ = qapp
    white = QColor(255, 255, 255, 255)

    # 1) Horizontal DISTANCE measurement: 0° vs 90° rotation clearly rotates rendered box & text
    base_spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(80.0, 180.0), Point2D(300.0, 180.0)),
        unit=MeasureUnit.M,
        comment="Long Label Text",
        label_style=LabelStyle(rotation=0.0, bg_color=(0.8, 0.9, 1.0)),
    )
    rot90_spec = replace(base_spec, label_style=replace(base_spec.label_style, rotation=90.0))
    item_0 = SelectableMeasurementItem(uid=10, spec=base_spec)
    item_90 = SelectableMeasurementItem(uid=11, spec=rot90_spec)

    assert item_0._label_angle_deg() == pytest.approx(0.0)
    assert item_90._label_angle_deg() == pytest.approx(90.0)

    img_0 = _render_item_on_backdrop(item_0, white, width=420, height=340)
    img_90 = _render_item_on_backdrop(item_90, white, width=420, height=340)
    # 90°-rotated wide label spills far above the horizontal label's top edge
    c = item_90._label_rect.center()
    above_band = QRectF(c.x() - 18.0, item_0._label_rect.top() - 32.0, 36.0, 22.0)
    assert _count_non_white(img_90, above_band) > 30
    assert _count_non_white(img_0, above_band) == 0

    # 2) align_with_line=True + user rotation combines additively on diagonal LINE & POLYLINE
    diag_line = TransformableAnnotationItem(
        uid=12,
        spec=AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(80.0, 100.0), Point2D(240.0, 260.0)),  # +45°
            text="Diagonal Caption",
            label_style=LabelStyle(align_with_line=True, rotation=25.0),
        ),
    )
    assert diag_line._caption_angle_deg() == pytest.approx(70.0)
    for zoom in (0.5, 1.0, 4.0):
        diag_line.set_view_zoom(zoom)
        diag_line.setSelected(True)
        lr = diag_line._label_rotate_handle_pos()
        rp = diag_line._rotate_handle_pos()
        assert diag_line.boundingRect().contains(lr)
        assert diag_line.shape().contains(lr)
        assert diag_line._hit_test_handle(lr) == ("label_rotate", "label_rotate")
        assert diag_line._hit_test_handle(rp) == ("rotate", "rotate")
        assert math.hypot(rp.x() - lr.x(), rp.y() - lr.y()) >= (
            (_ROTATE_HIT_RADIUS + _LABEL_ROTATE_HIT_RADIUS) / zoom
        )

    # 3) Horizontal measurement also keeps main rotate & mini label-rotate strictly separated
    for zoom in (0.5, 1.0, 3.0):
        item_0.set_view_zoom(zoom)
        item_0.setSelected(True)
        lr = item_0._label_rotate_handle_pos()
        rp = item_0._rotate_handle_pos()
        assert item_0.boundingRect().contains(lr)
        assert item_0.shape().contains(lr)
        assert item_0._hit_test_handle(lr) == ("label_rotate", -1)
        assert item_0._hit_test_handle(rp) == ("rotate", -1)
        assert math.hypot(rp.x() - lr.x(), rp.y() - lr.y()) >= (
            (_ROTATE_HIT_RADIUS + _LABEL_ROTATE_HIT_RADIUS) / zoom
        )


def test_interactive_mini_rotate_handle_drag_snap_hud_escape_lock_and_undo(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Mini-rotation handle rotates smoothly, supports Shift/Ctrl 10° snap, HUD, Esc, & 1 Undo."""
    scene = QGraphicsScene()
    m_spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(80.0, 200.0), Point2D(280.0, 200.0)),
        unit=MeasureUnit.M,
        comment="Belka B1",
        label_style=LabelStyle(rotation=13.5),
    )
    m_item = SelectableMeasurementItem(uid=20, spec=m_spec)
    scene.addItem(m_item)
    m_item.setSelected(True)

    hud_log: list[str] = []
    emitted: list[MeasurementSpec] = []
    m_item.set_interaction_callbacks(
        InteractionCallbacks(show_hud=lambda _p, txt: hud_log.append(txt))
    )
    m_item.spec_changed.connect(lambda _u, sp: emitted.append(sp))

    # Hover over mini-rotate handle shows CrossCursor and updates _hovered_handle
    lr = m_item._label_rotate_handle_pos()
    hov = QGraphicsSceneHoverEvent(QEvent.Type.GraphicsSceneHoverMove)
    hov.setPos(lr)
    hov.setScenePos(lr)
    m_item.hoverMoveEvent(hov)
    assert m_item.cursor().shape() == Qt.CursorShape.CrossCursor
    assert m_item._hovered_handle == ("label_rotate", -1)

    # Shift drag: 10° relative snap (starting at 13.5°, +14° raw -> +10° delta => 23.5°)
    center = m_item._label_rect.center()
    m_item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, lr))
    assert m_item._rotating_label is True
    assert m_item._active_handle == "label_rotate"

    init_ang = math.atan2(lr.y() - center.y(), lr.x() - center.x())
    ang_plus_14 = init_ang + math.radians(14.0)
    pt_shift = QPointF(
        center.x() + 40.0 * math.cos(ang_plus_14),
        center.y() + 40.0 * math.sin(ang_plus_14),
    )
    m_item.mouseMoveEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            pt_shift,
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert m_item.spec.points == m_spec.points
    assert m_item.spec.label_style.rotation == pytest.approx(23.5, abs=0.2)
    assert hud_log and "Δ" in hud_log[-1]

    # Ctrl drag: 10° global snap (starting at 13.5°, +4° raw -> snaps to global 20.0°)
    ang_plus_4 = init_ang + math.radians(4.0)
    pt_ctrl = QPointF(
        center.x() + 40.0 * math.cos(ang_plus_4),
        center.y() + 40.0 * math.sin(ang_plus_4),
    )
    m_item.mouseMoveEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            pt_ctrl,
            modifiers=Qt.KeyboardModifier.ControlModifier,
        )
    )
    assert m_item.spec.label_style.rotation == pytest.approx(20.0, abs=0.2)
    assert hud_log and "global" in hud_log[-1]

    # Release emits spec_changed once
    m_item.mouseReleaseEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseRelease,
            pt_ctrl,
            buttons=Qt.MouseButton.NoButton,
        )
    )
    assert len(emitted) == 1
    assert emitted[0].label_style.rotation == pytest.approx(20.0, abs=0.2)
    assert emitted[0].points == m_spec.points

    # Escape cancel restores pre-drag rotation and emits 0 spec_changed
    lr2 = m_item._label_rotate_handle_pos()
    m_item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, lr2))
    m_item.mouseMoveEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            QPointF(center.x() + 50.0, center.y()),
        )
    )
    assert m_item.spec.label_style.rotation != pytest.approx(20.0, abs=1.0)
    assert m_item.cancel_active_interaction() is True
    assert m_item.spec.label_style.rotation == pytest.approx(20.0, abs=0.2)
    assert len(emitted) == 1

    # Locked measurement blocks mini-rotate handle
    m_item.set_locked(True)
    m_item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, lr2))
    assert m_item._rotating_label is False

    # Annotation LINE with align_with_line=True on ~23° line: Ctrl global snap lands on 30° global
    sloped_dx = 200.0 * math.cos(math.radians(23.0))
    sloped_dy = 200.0 * math.sin(math.radians(23.0))
    a_item = TransformableAnnotationItem(
        uid=21,
        spec=AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(80.0, 120.0), Point2D(80.0 + sloped_dx, 120.0 + sloped_dy)),
            text="Spadek 2%",
            label_style=LabelStyle(align_with_line=True, rotation=0.0),
        ),
    )
    a_item.setSelected(True)
    alr = a_item._label_rotate_handle_pos()
    ac = a_item._label_rect.center()
    a_init = math.atan2(alr.y() - ac.y(), alr.x() - ac.x())
    a_item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, alr))
    assert a_item._rotating_label is True
    a_target = QPointF(
        ac.x() + 40.0 * math.cos(a_init + math.radians(6.0)),
        ac.y() + 40.0 * math.sin(a_init + math.radians(6.0)),
    )
    a_item.mouseMoveEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            a_target,
            modifiers=Qt.KeyboardModifier.ControlModifier,
        )
    )
    assert a_item._caption_angle_deg() == pytest.approx(30.0, abs=0.2)
    assert a_item.spec.label_style.rotation == pytest.approx(7.0, abs=0.2)
    a_item.cancel_active_interaction()
    assert a_item.spec.label_style.rotation == pytest.approx(0.0)

    # Full MainWindow integration: mini-rotate drag = 1 Undo step; Esc = 0 Undo steps
    pdf = create_multipage_pdf(tmp_path / "m18_rot_undo.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        win.resize(1200, 800)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        canvas = tab._canvas
        canvas.set_zoom(1.0)
        tab.set_mode(ViewerMode.SELECT)
        qapp.processEvents()

        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(100.0, 220.0), Point2D(320.0, 220.0)),
                unit=MeasureUnit.M,
                comment="Ściana A",
            )
        )
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ARROW,
                points=(Point2D(100.0, 360.0), Point2D(320.0, 360.0)),
                text="Nawiew",
            )
        )
        qapp.processEvents()

        def _drag_canvas(start: QPointF, end: QPointF, *, release: bool = True) -> None:
            vp0 = canvas.mapFromScene(start)
            vp1 = canvas.mapFromScene(end)
            ev_p = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(vp0),
                QPointF(canvas.viewport().mapToGlobal(vp0)),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            canvas.mousePressEvent(ev_p)
            ev_m = QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(vp1),
                QPointF(canvas.viewport().mapToGlobal(vp1)),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            canvas.mouseMoveEvent(ev_m)
            if release:
                ev_r = QMouseEvent(
                    QMouseEvent.Type.MouseButtonRelease,
                    QPointF(vp1),
                    QPointF(canvas.viewport().mapToGlobal(vp1)),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                canvas.mouseReleaseEvent(ev_r)

        # Measurement mini-rotate drag -> 1 Undo step
        canvas.select_overlay("measurement", m_uid)
        mi = canvas._measurement_items[m_uid]
        m_lr = mi._label_rotate_handle_pos()
        m_c = mi._label_rect.center()
        undo_before = tab.undo_stack.count()
        _drag_canvas(m_lr, QPointF(m_c.x() + 45.0, m_c.y()), release=True)
        assert tab.undo_stack.count() == undo_before + 1
        m_after = tab.session.get_measurement(m_uid)
        assert m_after is not None
        assert m_after.spec.label_style.rotation == pytest.approx(90.0, abs=3.0)
        assert m_after.spec.points[0].x == pytest.approx(100.0, abs=0.5)

        tab.undo_stack.undo()
        assert tab.session.get_measurement(m_uid).spec.label_style.rotation == pytest.approx(0.0)
        tab.undo_stack.redo()
        assert tab.session.get_measurement(m_uid).spec.label_style.rotation == pytest.approx(
            90.0, abs=3.0
        )

        # Arrow caption mini-rotate drag + Escape -> 0 Undo steps
        canvas.select_overlay("annotation", a_uid)
        ai = canvas._annotation_items[a_uid]
        a_lr = ai._label_rotate_handle_pos()
        a_c = ai._label_rect.center()
        undo_esc = tab.undo_stack.count()
        _drag_canvas(a_lr, QPointF(a_c.x() - 45.0, a_c.y()), release=False)
        assert canvas._has_active_overlay_drag() is True
        canvas.keyPressEvent(
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        )
        assert tab.undo_stack.count() == undo_esc
        assert tab.session.get_annotation(a_uid).spec.label_style.rotation == pytest.approx(0.0)

        # Arrow caption mini-rotate drag + release -> 1 Undo step
        _drag_canvas(a_lr, QPointF(a_c.x() - 45.0, a_c.y()), release=True)
        assert tab.undo_stack.count() == undo_esc + 1
        assert tab.session.get_annotation(a_uid).spec.label_style.rotation == pytest.approx(
            -90.0, abs=3.0
        )
        tab.undo_stack.undo()
        assert tab.session.get_annotation(a_uid).spec.label_style.rotation == pytest.approx(0.0)
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_pdf_export_label_rotation_measurements_annotations_and_flatten(tmp_path: Path) -> None:
    """PDF export rotates measurement & LINE/ARROW/POLYLINE labels and survives vector flatten."""
    src = _create_blank_pdf(tmp_path / "rot_src.pdf", width=520, height=440)
    orig_bytes = src.read_bytes()

    # 1) Measurement DISTANCE: rotation=0° vs rotation=90° and align_with_line + rotation
    out_m0 = tmp_path / "m_rot0.pdf"
    out_m90 = tmp_path / "m_rot90.pdf"
    m_base = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(80, 220), Point2D(360, 220)),
        comment="Wymiar główny ąćęłńóśźż",
        label_style=LabelStyle(
            shape=LabelShape.ROUNDED,
            border_style=LabelBorderStyle.SOLID,
            rotation=0.0,
        ),
    )
    apply_measurements(src, out_m0, [m_base])
    apply_measurements(
        src,
        out_m90,
        [replace(m_base, label_style=replace(m_base.label_style, rotation=90.0))],
    )
    assert src.read_bytes() == orig_bytes

    # 90°-rotated label renders ink far above the horizontal label box (y=120..165, x=205..235)
    above_clip = (205, 120, 235, 165)
    nw_0 = int(np.count_nonzero(np.any(_render_clip_rgb(out_m0, clip=above_clip) != 255, axis=2)))
    nw_90 = int(np.count_nonzero(np.any(_render_clip_rgb(out_m90, clip=above_clip) != 255, axis=2)))
    assert nw_0 == 0
    assert nw_90 > 80

    # align_with_line=True + rotation=25.0 differs from align_with_line=True + rotation=0.0
    out_al0 = tmp_path / "m_align0.pdf"
    out_al25 = tmp_path / "m_align25.pdf"
    sloped_pts = (Point2D(80, 120), Point2D(360, 260))
    apply_measurements(
        src,
        out_al0,
        [
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=sloped_pts,
                comment="Połać dachu",
                label_style=LabelStyle(align_with_line=True, rotation=0.0),
            )
        ],
    )
    apply_measurements(
        src,
        out_al25,
        [
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=sloped_pts,
                comment="Połać dachu",
                label_style=LabelStyle(align_with_line=True, rotation=25.0),
            )
        ],
    )
    arr_al0 = _render_clip_rgb(out_al0, dpi=96)
    arr_al25 = _render_clip_rgb(out_al25, dpi=96)
    assert int(np.count_nonzero(np.any(arr_al0 != arr_al25, axis=2))) > 200

    # 2) Annotations LINE, ARROW, POLYLINE with rotated captions + vector flattening
    out_a0 = tmp_path / "ann_rot0.pdf"
    out_a_rot = tmp_path / "ann_rot.pdf"
    out_a_flat = tmp_path / "ann_rot_flat.pdf"
    ann_specs_0 = [
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(60, 120), Point2D(280, 120)),
            text="Oś konstrukcyjna A",
            label_style=LabelStyle(rotation=0.0),
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.ARROW,
            points=(Point2D(60, 240), Point2D(280, 240)),
            text="Kierunek przepływu",
            label_style=LabelStyle(rotation=0.0),
        ),
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.POLYLINE,
            points=(Point2D(60, 360), Point2D(170, 330), Point2D(300, 370)),
            text="Trasa kablowa 1",
            label_style=LabelStyle(align_with_line=True, rotation=0.0),
        ),
    ]
    ann_specs_rot = [
        replace(ann_specs_0[0], label_style=LabelStyle(rotation=45.0)),
        replace(ann_specs_0[1], label_style=LabelStyle(rotation=-90.0)),
        replace(ann_specs_0[2], label_style=LabelStyle(align_with_line=True, rotation=30.0)),
    ]
    res0 = apply_annotations(src, out_a0, ann_specs_0)
    res_rot = apply_annotations(src, out_a_rot, ann_specs_rot)
    assert res0.status is OperationStatus.SUCCESS
    assert res_rot.status is OperationStatus.SUCCESS

    arr_a0 = _render_clip_rgb(out_a0, dpi=96)
    arr_arot = _render_clip_rgb(out_a_rot, dpi=96)
    assert int(np.count_nonzero(np.any(arr_a0 != arr_arot, axis=2))) > 500

    with pymupdf.open(out_a_rot) as doc:
        txt = doc[0].get_text()
        assert "Oś konstrukcyjna A" in txt
        assert "Kierunek przepływu" in txt
        assert "Trasa kablowa 1" in txt

    res_flat = flatten_pdf(out_a_rot, out_a_flat, FlattenConfig(mode=FlattenMode.VECTOR))
    assert res_flat.metrics["annotations_after"] == 0
    with pymupdf.open(out_a_flat) as doc:
        flat_txt = doc[0].get_text()
        assert "Oś konstrukcyjna A" in flat_txt
        assert "Kierunek przepływu" in flat_txt
        assert "Trasa kablowa 1" in flat_txt
