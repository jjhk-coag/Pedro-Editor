"""Tests for v0.3.0-m17 canvas styled labels, line end caps, and interactive label dragging."""

from __future__ import annotations

import math
import os
from dataclasses import replace
from pathlib import Path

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

from pedro_editor.core.annotations import AnnotationKind, AnnotationSpec
from pedro_editor.core.measure import (
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    LineEndStyle,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.viewer.canvas import ViewerMode
from pedro_editor.ui.viewer.transform_handles import (
    InteractionCallbacks,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    _build_label_shape_path,
    _draw_line_cap,
    _draw_styled_label,
    _normalize_upright_angle,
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


def _blank_canvas(width: int = 320, height: int = 240) -> QImage:
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor(255, 255, 255, 255))
    return img


def _count_non_white(img: QImage, rect: QRectF | None = None) -> int:
    if rect is None:
        x0, y0, x1, y1 = 0, 0, img.width(), img.height()
    else:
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


def _avg_luminance(img: QImage, rect: QRectF) -> float:
    x0 = max(0, int(math.floor(rect.left())))
    y0 = max(0, int(math.floor(rect.top())))
    x1 = min(img.width(), int(math.ceil(rect.right())))
    y1 = min(img.height(), int(math.ceil(rect.bottom())))
    total = 0.0
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = img.pixelColor(x, y)
            total += 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
            n += 1
    return total / max(1, n)


def _render_item(item: SelectableMeasurementItem | TransformableAnnotationItem) -> QImage:
    img = _blank_canvas(420, 320)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    item.paint(painter, QStyleOptionGraphicsItem(), None)
    painter.end()
    return img


def test_build_label_shape_path_all_7_shapes(qapp: QApplication) -> None:
    """All 7 LabelShape variants produce exact expected geometry."""
    _ = qapp
    rect = QRectF(50.0, 40.0, 100.0, 28.0)

    none_path = _build_label_shape_path(rect, LabelShape.NONE)
    assert none_path.isEmpty()

    rect_path = _build_label_shape_path(rect, LabelShape.RECT)
    assert rect_path.contains(QPointF(51.0, 41.0))
    assert rect_path.contains(rect.center())

    rounded_path = _build_label_shape_path(rect, LabelShape.ROUNDED)
    assert rounded_path.contains(rect.center())
    assert not rounded_path.contains(QPointF(50.3, 40.3))

    pill_path = _build_label_shape_path(rect, LabelShape.PILL)
    assert pill_path.contains(rect.center())
    assert not pill_path.contains(QPointF(52.0, 42.0))
    assert rounded_path.contains(QPointF(52.5, 42.5))

    hex_path = _build_label_shape_path(rect, LabelShape.HEXAGON)
    assert hex_path.contains(rect.center())
    assert not hex_path.contains(QPointF(51.0, 41.0))
    assert not hex_path.contains(QPointF(149.0, 67.0))
    assert hex_path.boundingRect().left() == pytest.approx(50.0, abs=0.5)
    assert hex_path.boundingRect().right() == pytest.approx(150.0, abs=0.5)

    underline_path = _build_label_shape_path(rect, LabelShape.UNDERLINE_ONLY)
    assert not underline_path.isEmpty()
    ub = underline_path.boundingRect()
    assert ub.left() == pytest.approx(50.0, abs=0.5)
    assert ub.right() == pytest.approx(150.0, abs=0.5)
    assert ub.height() == pytest.approx(0.0, abs=0.5)

    bubble_center = _build_label_shape_path(rect, LabelShape.BUBBLE)
    assert bubble_center.boundingRect().bottom() > rect.bottom() + 3.0
    assert bubble_center.contains(QPointF(rect.center().x(), rect.bottom() + 2.5))

    bubble_left = _build_label_shape_path(
        rect, LabelShape.BUBBLE, tail_target=QPointF(60.0, 95.0)
    )
    bubble_right = _build_label_shape_path(
        rect, LabelShape.BUBBLE, tail_target=QPointF(140.0, 95.0)
    )
    assert bubble_left.contains(QPointF(60.0, rect.bottom() + 2.0))
    assert not bubble_left.contains(QPointF(140.0, rect.bottom() + 2.0))
    assert bubble_right.contains(QPointF(140.0, rect.bottom() + 2.0))
    assert not bubble_right.contains(QPointF(60.0, rect.bottom() + 2.0))


def test_draw_styled_label_all_shapes_borders_transparency_rotation_and_leader(
    qapp: QApplication,
) -> None:
    """_draw_styled_label faithfully renders shapes, borders, opacity, rotation, and leader."""
    _ = qapp
    rect = QRectF(100.0, 80.0, 120.0, 30.0)
    red = QColor(210, 30, 30)

    # 1) All 7 shapes paint cleanly and visibly.
    for shape in LabelShape:
        img = _blank_canvas()
        painter = QPainter(img)
        style = LabelStyle(shape=shape, border_style=LabelBorderStyle.SOLID, bg_enabled=True)
        _draw_styled_label(painter, rect, "4.20 m", style, red)
        painter.end()
        assert _count_non_white(img, rect.adjusted(-4, -4, 4, 10)) > 20, f"Empty render: {shape}"
        if shape is LabelShape.BUBBLE:
            assert _count_non_white(img, QRectF(150.0, 111.0, 20.0, 10.0)) > 0
        if shape is LabelShape.NONE:
            # No background or border along top edge of rect.
            assert _count_non_white(img, QRectF(102.0, 79.0, 116.0, 3.0)) == 0

    # 2) All 5 border styles + no-bg transparency.
    no_border_img = _blank_canvas()
    p = QPainter(no_border_img)
    _draw_styled_label(
        p,
        rect,
        "NoBox",
        LabelStyle(bg_enabled=False, border_style=LabelBorderStyle.NONE),
        red,
    )
    p.end()
    assert _count_non_white(no_border_img, QRectF(101.0, 79.0, 118.0, 3.0)) == 0
    assert _count_non_white(no_border_img, rect.adjusted(10, 4, -10, -4)) > 15

    solid_img = _blank_canvas()
    p = QPainter(solid_img)
    _draw_styled_label(
        p,
        rect,
        "Solid",
        LabelStyle(bg_enabled=False, border_style=LabelBorderStyle.SOLID, border_width=1.5),
        red,
    )
    p.end()
    solid_top = _count_non_white(solid_img, QRectF(104.0, 79.0, 112.0, 3.0))

    dashed_img = _blank_canvas()
    p = QPainter(dashed_img)
    _draw_styled_label(
        p,
        rect,
        "Dashed",
        LabelStyle(bg_enabled=False, border_style=LabelBorderStyle.DASHED, border_width=1.5),
        red,
    )
    p.end()
    dashed_top = _count_non_white(dashed_img, QRectF(104.0, 79.0, 112.0, 3.0))
    assert 10 < dashed_top < solid_top

    dotted_img = _blank_canvas()
    p = QPainter(dotted_img)
    _draw_styled_label(
        p,
        rect,
        "Dotted",
        LabelStyle(bg_enabled=False, border_style=LabelBorderStyle.DOTTED, border_width=1.5),
        red,
    )
    p.end()
    dotted_top = _count_non_white(dotted_img, QRectF(104.0, 79.0, 112.0, 3.0))
    assert 5 < dotted_top < solid_top

    double_img = _blank_canvas()
    p = QPainter(double_img)
    _draw_styled_label(
        p,
        rect,
        "Double",
        LabelStyle(bg_enabled=False, border_style=LabelBorderStyle.DOUBLE, border_width=1.5),
        red,
    )
    p.end()
    double_top_band = _count_non_white(double_img, QRectF(108.0, 79.0, 104.0, 6.0))
    assert double_top_band > solid_top

    # 3) Independent overall opacity & bg_opacity + custom text/border colors.
    full_img = _blank_canvas()
    p = QPainter(full_img)
    _draw_styled_label(
        p,
        rect,
        "Opaque",
        LabelStyle(
            opacity=1.0,
            bg_enabled=True,
            bg_color=(0.1, 0.2, 0.8),
            bg_opacity=0.95,
            border_color=(0.0, 0.6, 0.2),
            text_color=(1.0, 1.0, 1.0),
        ),
        red,
    )
    p.end()

    faded_img = _blank_canvas()
    p = QPainter(faded_img)
    _draw_styled_label(
        p,
        rect,
        "Opaque",
        LabelStyle(
            opacity=0.25,
            bg_enabled=True,
            bg_color=(0.1, 0.2, 0.8),
            bg_opacity=0.95,
            border_color=(0.0, 0.6, 0.2),
            text_color=(1.0, 1.0, 1.0),
        ),
        red,
    )
    p.end()
    assert _avg_luminance(faded_img, rect) > _avg_luminance(full_img, rect) + 40.0

    # 4) Upright angle normalization strictly in [-90, 90] and diagonal painting.
    for raw in (-180.0, -135.0, -90.0, -45.0, 0.0, 45.0, 90.0, 135.0, 180.0, 225.0):
        norm = _normalize_upright_angle(raw)
        assert -90.0 <= norm <= 90.0

    rot_img = _blank_canvas()
    p = QPainter(rot_img)
    _draw_styled_label(
        p,
        rect,
        "Diagonal 45°",
        LabelStyle(align_with_line=True, bg_color=(0.8, 0.9, 1.0)),
        red,
        angle_deg=135.0,
    )
    p.end()
    # Rotated by -45° extends ink vertically above y=80 and below y=110.
    assert _count_non_white(rot_img, QRectF(120.0, 50.0, 80.0, 26.0)) > 15
    assert _count_non_white(rot_img, QRectF(120.0, 114.0, 80.0, 26.0)) > 15

    # 5) Leader line threshold (hypot > 18 and show_leader) + stops at border (never cuts text).
    anchor = QPointF(160.0, 180.0)
    near_rect = QRectF(110.0, 150.0, 100.0, 24.0)
    near_img = _blank_canvas()
    p = QPainter(near_img)
    _draw_styled_label(
        p,
        near_rect,
        "Near",
        LabelStyle(offset_x=10.0, offset_y=-10.0, show_leader=True),
        red,
        anchor_pt=anchor,
        show_leader=True,
    )
    p.end()
    assert _count_non_white(near_img, QRectF(156.0, 176.0, 8.0, 8.0)) == 0

    far_rect = QRectF(110.0, 60.0, 100.0, 24.0)
    far_img = _blank_canvas()
    p = QPainter(far_img)
    _draw_styled_label(
        p,
        far_rect,
        "Far",
        LabelStyle(offset_x=0.0, offset_y=-80.0, show_leader=True, bg_enabled=False),
        red,
        anchor_pt=anchor,
        show_leader=True,
    )
    p.end()
    assert _count_non_white(far_img, QRectF(154.0, 95.0, 12.0, 75.0)) > 10

    no_leader_img = _blank_canvas()
    p = QPainter(no_leader_img)
    _draw_styled_label(
        p,
        far_rect,
        "Far",
        LabelStyle(offset_x=0.0, offset_y=-80.0, show_leader=False, bg_enabled=False),
        red,
        anchor_pt=anchor,
        show_leader=False,
    )
    p.end()
    assert _count_non_white(no_leader_img, QRectF(154.0, 95.0, 12.0, 75.0)) == 0


def test_draw_line_cap_all_7_styles(qapp: QApplication) -> None:
    """All 7 LineEndStyle variants paint distinct, geometrically accurate vector caps."""
    _ = qapp
    prev_pt = QPointF(40.0, 100.0)
    tip = QPointF(160.0, 100.0)
    color = QColor(20, 60, 180)

    rendered: dict[LineEndStyle, QImage] = {}
    for cap in LineEndStyle:
        img = _blank_canvas(220, 180)
        p = QPainter(img)
        _draw_line_cap(p, tip, prev_pt, cap, color, line_width=2.0)
        p.end()
        rendered[cap] = img

    assert _count_non_white(rendered[LineEndStyle.NONE]) == 0
    assert _count_non_white(rendered[LineEndStyle.BUTT], QRectF(157.0, 90.0, 6.0, 20.0)) > 8
    assert _count_non_white(rendered[LineEndStyle.BUTT], QRectF(145.0, 95.0, 8.0, 10.0)) == 0

    # CLOSED_ARROW fills interior behind tip; OPEN_ARROW leaves interior hollow.
    closed_center = rendered[LineEndStyle.CLOSED_ARROW].pixelColor(152, 100)
    open_center = rendered[LineEndStyle.OPEN_ARROW].pixelColor(152, 100)
    assert closed_center.red() < 150
    assert open_center.red() > 245
    assert _count_non_white(rendered[LineEndStyle.OPEN_ARROW], QRectF(142.0, 90.0, 22.0, 20.0)) > 15

    # TICK draws a 45° architectural slash (top-right / bottom-left diagonal inked, other empty).
    tick_img = rendered[LineEndStyle.TICK]
    assert _count_non_white(tick_img, QRectF(162.0, 92.0, 6.0, 6.0)) > 0
    assert _count_non_white(tick_img, QRectF(152.0, 102.0, 6.0, 6.0)) > 0
    assert _count_non_white(tick_img, QRectF(151.0, 91.0, 5.0, 5.0)) == 0

    # DOT & DIAMOND both paint solid center at tip.
    assert rendered[LineEndStyle.DOT].pixelColor(160, 100).red() < 150
    assert rendered[LineEndStyle.DIAMOND].pixelColor(160, 100).red() < 150
    assert _count_non_white(rendered[LineEndStyle.DIAMOND], QRectF(164.0, 98.0, 4.0, 4.0)) > 0


def test_selectable_measurement_item_styles_show_value_caps_and_bounds(
    qapp: QApplication,
) -> None:
    """SelectableMeasurementItem respects show_value, label_style, end_cap, and rotated bounds."""
    _ = qapp
    # 1) show_value=False hides numeric value (comment-only or completely omitted).
    spec_comment_only = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(60.0, 140.0), Point2D(260.0, 140.0)),
        unit=MeasureUnit.M,
        comment="Belka B1",
        end_cap=LineEndStyle.TICK,
        label_style=LabelStyle(
            shape=LabelShape.PILL,
            border_style=LabelBorderStyle.DASHED,
            bg_enabled=False,
            show_value=False,
            offset_x=45.0,
            offset_y=-35.0,
            show_leader=True,
        ),
    )
    item = SelectableMeasurementItem(uid=1, spec=spec_comment_only)
    assert item._label_text == "Belka B1"
    assert not item._label_rect.isEmpty()
    assert item.boundingRect().contains(item._label_rect)
    assert item.shape().contains(item._label_rect.center())
    img = _render_item(item)
    # Architectural tick caps visible at BOTH endpoints (x=60 and x=260).
    assert _count_non_white(img, QRectF(52.0, 132.0, 16.0, 16.0)) > 10
    assert _count_non_white(img, QRectF(252.0, 132.0, 16.0, 16.0)) > 10

    spec_no_label = replace(spec_comment_only, comment=None)
    item.update_spec(spec_no_label)
    assert item._label_text == ""
    assert item._label_rect.isEmpty()
    _render_item(item)

    # 2) POLYLINE with DIAMOND caps + align_with_line=True on diagonal segment.
    poly_spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.POLYLINE,
        points=(Point2D(60.0, 220.0), Point2D(160.0, 120.0), Point2D(280.0, 160.0)),
        unit=MeasureUnit.M,
        end_cap=LineEndStyle.DIAMOND,
        label_style=LabelStyle(
            shape=LabelShape.BUBBLE,
            border_style=LabelBorderStyle.DOUBLE,
            align_with_line=True,
        ),
    )
    poly_item = SelectableMeasurementItem(uid=2, spec=poly_spec)
    assert poly_item._label_angle_deg() != 0.0
    assert poly_item.boundingRect().contains(poly_item._label_rect.center())
    assert poly_item.shape().contains(poly_item._label_rect.center())
    poly_img = _render_item(poly_item)
    assert _count_non_white(poly_img, QRectF(52.0, 212.0, 16.0, 16.0)) > 10
    assert _count_non_white(poly_img, QRectF(272.0, 152.0, 16.0, 16.0)) > 10

    # 3) AREA and ANGLE paint cleanly with custom label_style.
    area_item = SelectableMeasurementItem(
        uid=3,
        spec=MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.AREA,
            points=(
                Point2D(60.0, 80.0),
                Point2D(200.0, 80.0),
                Point2D(200.0, 180.0),
                Point2D(60.0, 180.0),
            ),
            label_style=LabelStyle(shape=LabelShape.HEXAGON, border_style=LabelBorderStyle.DOTTED),
        ),
    )
    assert _count_non_white(_render_item(area_item)) > 100

    angle_item = SelectableMeasurementItem(
        uid=4,
        spec=MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.ANGLE,
            points=(Point2D(180.0, 120.0), Point2D(100.0, 120.0), Point2D(100.0, 200.0)),
            label_style=LabelStyle(shape=LabelShape.UNDERLINE_ONLY, bg_enabled=False),
        ),
    )
    assert angle_item._label_text == "90.0°"
    assert _count_non_white(_render_item(angle_item)) > 50


def test_transformable_annotation_caps_captions_and_text_callout_styles(
    qapp: QApplication,
) -> None:
    """LINE/ARROW/POLYLINE render start/end caps + styled captions; TEXT/CALLOUT respect style."""
    _ = qapp
    # 1) LINE with DOT start cap, TICK end cap, and styled Polish caption.
    line_spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.LINE,
        points=(Point2D(60.0, 160.0), Point2D(280.0, 160.0)),
        color=(0.1, 0.35, 0.8),
        line_width=2.0,
        text="Oś A-1 — przekrój",
        line_start_cap=LineEndStyle.DOT,
        line_end_cap=LineEndStyle.TICK,
        label_style=LabelStyle(
            shape=LabelShape.ROUNDED,
            border_style=LabelBorderStyle.DASHED,
            offset_x=40.0,
            offset_y=-45.0,
            show_leader=True,
        ),
    )
    line_item = TransformableAnnotationItem(uid=10, spec=line_spec)
    assert not line_item._label_rect.isEmpty()
    assert line_item.boundingRect().contains(line_item._label_rect)
    assert line_item.shape().contains(line_item._label_rect.center())
    img = _render_item(line_item)
    assert _count_non_white(img, QRectF(52.0, 152.0, 16.0, 16.0)) > 10
    assert _count_non_white(img, QRectF(272.0, 152.0, 16.0, 16.0)) > 10
    assert _count_non_white(img, line_item._label_rect) > 40

    # Blank/whitespace text omits caption box completely.
    line_item.update_spec(replace(line_spec, text="   "))
    assert line_item._label_rect.isEmpty()

    # 2) ARROW keeps default CLOSED_ARROW end cap when line_end_cap is None, plus caption.
    arrow_spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.ARROW,
        points=(Point2D(60.0, 140.0), Point2D(240.0, 140.0)),
        text="Kierunek spadku",
        line_start_cap=LineEndStyle.BUTT,
        label_style=LabelStyle(shape=LabelShape.BUBBLE, border_style=LabelBorderStyle.SOLID),
    )
    arrow_item = TransformableAnnotationItem(uid=11, spec=arrow_spec)
    arrow_img = _render_item(arrow_item)
    assert _count_non_white(arrow_img, QRectF(224.0, 132.0, 20.0, 16.0)) > 15
    assert _count_non_white(arrow_img, arrow_item._label_rect) > 30

    # 3) POLYLINE with custom caps and caption.
    poly_spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.POLYLINE,
        points=(Point2D(60.0, 200.0), Point2D(150.0, 130.0), Point2D(270.0, 180.0)),
        text="Trasa kablowa",
        line_start_cap=LineEndStyle.DIAMOND,
        line_end_cap=LineEndStyle.OPEN_ARROW,
        label_style=LabelStyle(
            shape=LabelShape.HEXAGON,
            border_style=LabelBorderStyle.DOUBLE,
            align_with_line=True,
        ),
    )
    poly_item = TransformableAnnotationItem(uid=12, spec=poly_spec)
    assert not poly_item._label_rect.isEmpty()
    assert poly_item.shape().contains(poly_item._label_rect.center())
    poly_img = _render_item(poly_item)
    assert _count_non_white(poly_img, QRectF(52.0, 192.0, 16.0, 16.0)) > 10
    assert _count_non_white(poly_img, QRectF(255.0, 168.0, 22.0, 22.0)) > 10

    # 4) TEXT and CALLOUT respect label_style shape & border_style while keeping defaults intact.
    for kind in (AnnotationKind.TEXT, AnnotationKind.CALLOUT):
        for shape in (
            LabelShape.RECT,
            LabelShape.ROUNDED,
            LabelShape.PILL,
            LabelShape.HEXAGON,
            LabelShape.BUBBLE,
        ):
            for border in LabelBorderStyle:
                spec = AnnotationSpec(
                    page_number=1,
                    kind=kind,
                    x=100.0,
                    y=80.0,
                    width=140.0,
                    height=48.0,
                    text="Uwaga projektowa",
                    anchor=Point2D(50.0, 170.0) if kind is AnnotationKind.CALLOUT else None,
                    label_style=LabelStyle(shape=shape, border_style=border),
                )
                ann_item = TransformableAnnotationItem(uid=20, spec=spec)
                rendered = _render_item(ann_item)
                assert _count_non_white(rendered, QRectF(95.0, 75.0, 150.0, 62.0)) > 30


def test_interactive_label_drag_measurement_hud_escape_lock_and_handle_priority(
    qapp: QApplication,
) -> None:
    """Selected measurement label drags only offset_x/offset_y with HUD, Escape, handle priority."""
    _ = qapp
    scene = QGraphicsScene()
    spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(80.0, 160.0), Point2D(280.0, 160.0)),
        unit=MeasureUnit.M,
        calibration=ScaleCalibration.from_ratio(1.0),
        comment="Oś główna",
    )
    item = SelectableMeasurementItem(uid=5, spec=spec)
    scene.addItem(item)

    hud_messages: list[str] = []
    hud_hidden: list[int] = []
    emitted: list[MeasurementSpec] = []
    item.set_interaction_callbacks(
        InteractionCallbacks(
            show_hud=lambda _pt, txt: hud_messages.append(txt),
            hide_hud=lambda: hud_hidden.append(1),
        )
    )
    item.spec_changed.connect(lambda _uid, updated: emitted.append(updated))

    # Must be selected first for label drag.
    item.setSelected(True)
    # Pick a point inside label rect that does NOT collide with the rotate handle (midpoint, y-26).
    label_pt = QPointF(item._label_rect.left() + 8.0, item._label_rect.bottom() - 5.0)
    assert item._hit_test_handle(label_pt) is None
    assert item._hit_test_label(label_pt) is True

    # Hover shows OpenHandCursor over label.
    hov = QGraphicsSceneHoverEvent(QEvent.Type.GraphicsSceneHoverMove)
    hov.setPos(label_pt)
    hov.setScenePos(label_pt)
    item.hoverMoveEvent(hov)
    assert item.cursor().shape() == Qt.CursorShape.OpenHandCursor

    # Drag label by (+55, -35) -> ONLY label_style offset changes; points remain untouched!
    item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, label_pt))
    assert item._dragging_label is True
    assert item._active_handle == "label"
    assert item._dragging_body is False

    target_pt = label_pt + QPointF(55.0, -35.0)
    item.mouseMoveEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMouseMove, target_pt))
    assert item.spec.points == spec.points
    assert item.spec.label_style.offset_x == pytest.approx(55.0)
    assert item.spec.label_style.offset_y == pytest.approx(-35.0)
    assert hud_messages and "ΔX" in hud_messages[-1] and "ΔY" in hud_messages[-1]

    item.mouseReleaseEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseRelease,
            target_pt,
            buttons=Qt.MouseButton.NoButton,
        )
    )
    assert len(emitted) == 1
    assert emitted[0].points == spec.points
    assert emitted[0].label_style.offset_x == pytest.approx(55.0)
    assert emitted[0].label_style.offset_y == pytest.approx(-35.0)
    assert hud_hidden

    # Escape cancel restores pre-drag offset and emits NO spec_changed.
    new_lbl_pt = item._label_rect.center()
    item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, new_lbl_pt))
    item.mouseMoveEvent(
        _scene_mouse_ev(QEvent.Type.GraphicsSceneMouseMove, new_lbl_pt + QPointF(40.0, 25.0))
    )
    assert item.spec.label_style.offset_x == pytest.approx(95.0)
    assert item.cancel_active_interaction() is True
    assert item.spec.label_style.offset_x == pytest.approx(55.0)
    assert item.spec.label_style.offset_y == pytest.approx(-35.0)
    assert len(emitted) == 1

    # Handle priority: even if label overlaps a vertex or rotate handle, handle wins!
    rot_pt = item._rotate_handle_pos()
    item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, rot_pt))
    assert item._rotating is True
    assert item._dragging_label is False
    item.cancel_active_interaction()

    v0_pt = QPointF(spec.points[0].x, spec.points[0].y)
    item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, v0_pt))
    assert item._active_vertex == 0
    assert item._dragging_label is False
    item.cancel_active_interaction()

    # Locked item blocks label dragging.
    item.set_locked(True)
    locked_lbl = item._label_rect.center()
    item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, locked_lbl))
    assert item._dragging_label is False


def test_interactive_label_drag_annotations_rotated_hit_and_mainwindow_undo(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """LINE/ARROW/POLYLINE captions drag smoothly with HUD, Escape, rotated hit, and 1 Undo step."""
    # 1) Diagonal LINE with align_with_line=True -> rotated hit-test & label drag.
    diag_spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.LINE,
        points=(Point2D(80.0, 100.0), Point2D(240.0, 260.0)),
        text="Spadek 2%",
        label_style=LabelStyle(align_with_line=True, show_leader=True),
    )
    diag_item = TransformableAnnotationItem(uid=30, spec=diag_spec)
    diag_item.setSelected(True)
    hud_log: list[str] = []
    emitted: list[AnnotationSpec] = []
    diag_item.set_interaction_callbacks(
        InteractionCallbacks(show_hud=lambda _p, t: hud_log.append(t))
    )
    diag_item.spec_changed.connect(lambda _u, s: emitted.append(s))

    lbl_c = diag_item._label_rect.center()
    assert diag_item._hit_test_label(lbl_c) is True
    assert diag_item._hit_test_label(lbl_c + QPointF(0.0, 60.0)) is False

    diag_item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, lbl_c))
    assert diag_item._dragging_label is True
    assert diag_item._active_handle == "label"
    diag_item.mouseMoveEvent(
        _scene_mouse_ev(QEvent.Type.GraphicsSceneMouseMove, lbl_c + QPointF(-35.0, -25.0))
    )
    assert diag_item.spec.points == diag_spec.points
    assert diag_item.spec.label_style.offset_x == pytest.approx(-35.0)
    assert diag_item.spec.label_style.offset_y == pytest.approx(-25.0)
    assert hud_log and "ΔX" in hud_log[-1]
    diag_item.mouseReleaseEvent(
        _scene_mouse_ev(
            QEvent.Type.GraphicsSceneMouseRelease,
            lbl_c + QPointF(-35.0, -25.0),
            buttons=Qt.MouseButton.NoButton,
        )
    )
    assert len(emitted) == 1

    # Escape restores offset on POLYLINE caption too.
    poly_item = TransformableAnnotationItem(
        uid=31,
        spec=AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.POLYLINE,
            points=(Point2D(60.0, 120.0), Point2D(150.0, 150.0), Point2D(250.0, 110.0)),
            text="Kanał wentylacyjny",
        ),
    )
    poly_item.setSelected(True)
    pc = QPointF(poly_item._label_rect.left() + 8.0, poly_item._label_rect.bottom() - 5.0)
    poly_item.mousePressEvent(_scene_mouse_ev(QEvent.Type.GraphicsSceneMousePress, pc))
    assert poly_item._dragging_label is True
    poly_item.mouseMoveEvent(
        _scene_mouse_ev(QEvent.Type.GraphicsSceneMouseMove, pc + QPointF(30.0, -40.0))
    )
    assert poly_item.cancel_active_interaction() is True
    assert poly_item.spec.label_style.offset_x == pytest.approx(0.0)
    assert poly_item.spec.label_style.offset_y == pytest.approx(0.0)

    # 2) Full MainWindow integration: dragging measurement & arrow labels produces 1 Undo step each.
    pdf = create_multipage_pdf(tmp_path / "m17_label_drag.pdf", num_pages=1)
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
                comment="Długość ściany",
            )
        )
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.ARROW,
                points=(Point2D(100.0, 340.0), Point2D(320.0, 340.0)),
                text="Wlot powietrza",
            )
        )
        qapp.processEvents()

        def _drag_canvas(start: QPointF, end: QPointF, *, release: bool = True) -> None:
            vp0 = canvas.mapFromScene(start)
            vp1 = canvas.mapFromScene(end)
            for etype, vp, btn, btns in (
                (
                    QMouseEvent.Type.MouseButtonPress,
                    vp0,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                ),
                (
                    QMouseEvent.Type.MouseMove,
                    vp1,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                ),
            ):
                ev = QMouseEvent(
                    etype,
                    QPointF(vp),
                    QPointF(canvas.viewport().mapToGlobal(vp)),
                    btn,
                    btns,
                    Qt.KeyboardModifier.NoModifier,
                )
                if etype == QMouseEvent.Type.MouseButtonPress:
                    canvas.mousePressEvent(ev)
                else:
                    canvas.mouseMoveEvent(ev)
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

        # Drag measurement label -> 1 Undo step!
        canvas.select_overlay("measurement", m_uid)
        m_item = canvas._measurement_items[m_uid]
        m_start = QPointF(m_item._label_rect.left() + 8.0, m_item._label_rect.bottom() - 4.0)
        undo_before = tab.undo_stack.count()
        _drag_canvas(m_start, m_start + QPointF(50.0, -30.0))
        assert tab.undo_stack.count() == undo_before + 1
        m_after = tab.session.get_measurement(m_uid)
        assert m_after is not None
        assert m_after.spec.label_style.offset_x == pytest.approx(50.0, abs=2.0)
        assert m_after.spec.label_style.offset_y == pytest.approx(-30.0, abs=2.0)
        assert m_after.spec.points[0].x == pytest.approx(100.0, abs=0.5)

        tab.undo_stack.undo()
        assert tab.session.get_measurement(m_uid).spec.label_style.offset_x == pytest.approx(0.0)
        tab.undo_stack.redo()
        assert tab.session.get_measurement(m_uid).spec.label_style.offset_x == pytest.approx(
            50.0, abs=2.0
        )

        # Drag arrow caption & cancel via Escape key -> 0 Undo steps added!
        canvas.select_overlay("annotation", a_uid)
        a_item = canvas._annotation_items[a_uid]
        a_start = QPointF(a_item._label_rect.left() + 8.0, a_item._label_rect.bottom() - 4.0)
        undo_before_esc = tab.undo_stack.count()
        _drag_canvas(a_start, a_start + QPointF(45.0, -35.0), release=False)
        assert canvas._has_active_overlay_drag() is True
        canvas.keyPressEvent(
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        )
        assert tab.undo_stack.count() == undo_before_esc
        assert tab.session.get_annotation(a_uid).spec.label_style.offset_x == pytest.approx(0.0)

        # Drag arrow caption & release -> 1 Undo step!
        _drag_canvas(a_start, a_start + QPointF(45.0, -35.0), release=True)
        assert tab.undo_stack.count() == undo_before_esc + 1
        assert tab.session.get_annotation(a_uid).spec.label_style.offset_x == pytest.approx(
            45.0, abs=2.0
        )
        assert tab.session.get_annotation(a_uid).spec.points[0].x == pytest.approx(100.0, abs=0.5)
        tab.undo_stack.undo()
        assert tab.session.get_annotation(a_uid).spec.label_style.offset_x == pytest.approx(0.0)
    finally:
        win._viewer_tab.close_all_documents()
        win.close()
