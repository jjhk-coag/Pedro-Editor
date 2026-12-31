"""Tests for v0.3.0-m13: burst zoom coalescing, dock icons, 10°/10pt & zero-gap resize snap."""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtWidgets import QApplication, QGraphicsSceneMouseEvent

from pedro_editor.core.annotations import AnnotationKind, AnnotationSpec
from pedro_editor.core.measure import MeasurementKind, MeasurementSpec, MeasureUnit, Point2D
from pedro_editor.core.redaction import RedactionBox
from pedro_editor.core.stamps import (
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    render_stamp_image,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.theme import build_stylesheet
from pedro_editor.ui.viewer.canvas import TiledPageItem
from pedro_editor.ui.viewer.transform_handles import (
    HandleRole,
    InteractionCallbacks,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableRedactionItem,
    TransformableStampItem,
    snap_point_to_angle_step,
    snap_point_to_rects,
    snap_resize_edges,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _mouse_ev(
    etype: QEvent.Type,
    pos: QPointF,
    scene_pos: QPointF,
    *,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QGraphicsSceneMouseEvent:
    ev = QGraphicsSceneMouseEvent(etype)
    ev.setPos(pos)
    ev.setScenePos(scene_pos)
    ev.setButton(Qt.MouseButton.LeftButton)
    ev.setButtons(Qt.MouseButton.LeftButton)
    ev.setModifiers(modifiers)
    return ev


def test_burst_zoom_coalesces_hd_requests_and_strictly_defers_swaps(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf_path = create_large_format_a0_pdf(tmp_path / "burst_m13.pdf")
    win = MainWindow()
    try:
        win.resize(1280, 800)
        win.show()
        qapp.processEvents()
        win._viewer_tab.open_document(pdf_path)
        qapp.processEvents()
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        req_calls: list[float] = []
        orig_req = page_item.request_hd_viewport

        def spy_req(target_zoom: float, visible_rect: QRectF, *, dpr: float = 1.0) -> None:
            req_calls.append(target_zoom)
            orig_req(target_zoom, visible_rect, dpr=dpr)

        page_item.request_hd_viewport = spy_req  # type: ignore[method-assign]

        vp_pos = QPointF(canvas.viewport().width() * 0.45, canvas.viewport().height() * 0.42)
        for _ in range(10):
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
            canvas._on_smooth_zoom_tick()

        # Zero wasted mid-burst PDFium requests!
        assert req_calls == []
        assert canvas._hd_request_timer.isActive()

        # Coalesced timer fires exactly ONE request for the latest destination target
        canvas._dispatch_coalesced_hd()
        assert len(req_calls) == 1

        # Strict deferral: even with old _last_hd_swap_time, interactive zoom MUST defer HD upload
        page_item._applied_generation = 0
        page_item._generation = 5
        page_item._last_hd_swap_time = 0.0
        img_old = QImage(200, 150, QImage.Format.Format_RGB32)
        img_old.fill(Qt.GlobalColor.white)
        page_item._promote_hd(1, 1.0, QRectF(0, 0, 200, 150), img_old)
        page_item.set_interactive_zooming(True)
        img_new = QImage(220, 160, QImage.Format.Format_RGB32)
        img_new.fill(Qt.GlobalColor.lightGray)
        page_item.apply_hd_viewport(5, page_item._doc_key, 0, 3.0, QRectF(0, 0, 220, 160), img_new)
        assert page_item._deferred_hd is not None
        assert page_item._hd_zoom == 1.0
        assert page_item.flush_deferred_hd() is True
        assert page_item._hd_zoom == 3.0
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_dock_close_and_float_icons_are_visible_at_rest(qapp: QApplication) -> None:
    _ = qapp
    for theme in ("dark", "light"):
        qss = build_stylesheet(theme)  # type: ignore[arg-type]
        assert "titlebar-close-icon: url(" in qss
        assert "titlebar-normal-icon: url(" in qss
        assert "titlebar-close-icon: none" not in qss
        assert "titlebar-normal-icon: none" not in qss
        assert "QDockWidget::close-button" in qss
        assert "QDockWidget::float-button" in qss


def test_10deg_angle_snap_and_10pt_ctrl_resize_snap(qapp: QApplication) -> None:
    _ = qapp
    anchor = Point2D(0.0, 0.0)
    ang13 = math.radians(13.0)
    snapped = snap_point_to_angle_step(
        anchor, Point2D(100.0 * math.cos(ang13), 100.0 * math.sin(ang13)), ctrl_held=True
    )
    got_deg = math.degrees(math.atan2(snapped.y, snapped.x))
    assert abs(got_deg - 10.0) < 0.05

    rect_item = TransformableAnnotationItem(
        1,
        AnnotationSpec(
            page_number=1, kind=AnnotationKind.RECT, x=50.0, y=50.0, width=100.0, height=60.0
        ),
    )
    rect_item.setSelected(True)
    se = QPointF(150.0, 110.0)
    rect_item.mousePressEvent(_mouse_ev(QEvent.Type.GraphicsSceneMousePress, se, se))
    rect_item.mouseMoveEvent(
        _mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            se + QPointF(23.0, 14.0),
            se + QPointF(23.0, 14.0),
            modifiers=Qt.KeyboardModifier.ControlModifier,
        )
    )
    assert rect_item.spec.width == 120.0
    assert rect_item.spec.height == 70.0


def test_zero_gap_exact_contours_and_shift_resize_magnetic_snap(qapp: QApplication) -> None:
    _ = qapp
    # 1) Stamp renders ink right up to the border (no transparent air margin!)
    stamp_spec = StampSpec(
        kind=StampKind.PRESET,
        preset=StampPreset.APPROVED,
        placement=StampPlacement(page_number=1, x=0.0, y=0.0, width=180.0, height=72.0),
    )
    pil_img = render_stamp_image(stamp_spec, dpi=144)
    bbox = pil_img.getbbox()
    assert bbox is not None
    assert bbox[0] == 0 and bbox[1] == 0
    assert bbox[2] >= pil_img.width - 1 and bbox[3] >= pil_img.height - 1

    # 2) Pure helpers snap moving edge/vertex flush (0.000 pt gap)
    neighbor = QRectF(200.0, 50.0, 100.0, 80.0)
    sdx, sdy, guides = snap_resize_edges(
        QRectF(50.0, 50.0, 145.0, 80.0), HandleRole.E, [neighbor], threshold=10.0
    )
    assert abs((50.0 + 145.0 + sdx) - neighbor.left()) < 1e-6
    assert sdy == 0.0 and guides

    v_snapped, v_guides = snap_point_to_rects(Point2D(196.0, 53.0), [neighbor], threshold=10.0)
    assert abs(v_snapped.x - 200.0) < 1e-6
    assert abs(v_snapped.y - 50.0) < 1e-6
    assert v_guides

    # 3) Live Shift resize snap on RECT, Redaction, Stamp, Measurement AREA & LINE vertex
    shown_guides: list[tuple[QPointF, QPointF]] = []
    cb = InteractionCallbacks(
        get_other_rects=lambda *_args: [neighbor],
        show_guides=lambda segs, _c: shown_guides.extend(segs),
        clear_guides=lambda: shown_guides.clear(),
    )

    # RECT zero-gap Shift resize
    rect_item = TransformableAnnotationItem(
        10,
        AnnotationSpec(
            page_number=1, kind=AnnotationKind.RECT, x=50.0, y=50.0, width=100.0, height=80.0
        ),
    )
    rect_item.set_interaction_callbacks(cb)
    rect_item.setSelected(True)
    e_pt = QPointF(150.0, 90.0)
    rect_item.mousePressEvent(_mouse_ev(QEvent.Type.GraphicsSceneMousePress, e_pt, e_pt))
    rect_item.mouseMoveEvent(
        _mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            QPointF(195.0, 90.0),
            QPointF(195.0, 90.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs(rect_item.scene_content_rect().right() - neighbor.left()) < 1e-6

    # Redaction zero-gap Shift resize
    red = TransformableRedactionItem(
        11, RedactionBox(page_number=1, x=50.0, y=50.0, width=100.0, height=80.0)
    )
    red.set_interaction_callbacks(cb)
    red.setSelected(True)
    red.mousePressEvent(_mouse_ev(QEvent.Type.GraphicsSceneMousePress, e_pt, e_pt))
    red.mouseMoveEvent(
        _mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            QPointF(196.0, 90.0),
            QPointF(196.0, 90.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs(red.scene_content_rect().right() - neighbor.left()) < 1e-6

    # Stamp zero-gap Shift resize
    st = TransformableStampItem(
        12,
        StampSpec(
            kind=StampKind.PRESET,
            preset=StampPreset.APPROVED,
            placement=StampPlacement(page_number=1, x=50.0, y=50.0, width=100.0, height=80.0),
        ),
    )
    st.set_interaction_callbacks(cb)
    st.setSelected(True)
    st_e = QPointF(100.0, 40.0)
    st.mousePressEvent(_mouse_ev(QEvent.Type.GraphicsSceneMousePress, st_e, QPointF(150.0, 90.0)))
    st.mouseMoveEvent(
        _mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            QPointF(146.0, 40.0),
            QPointF(196.0, 90.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs(st.scene_content_rect().right() - neighbor.left()) < 1e-6

    # Measurement AREA edge stretch Shift snap
    area = SelectableMeasurementItem(
        13,
        MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.AREA,
            points=(
                Point2D(50.0, 50.0),
                Point2D(150.0, 50.0),
                Point2D(150.0, 130.0),
                Point2D(50.0, 130.0),
            ),
            unit=MeasureUnit.M,
        ),
    )
    area.set_interaction_callbacks(cb)
    area.setSelected(True)
    area.mousePressEvent(_mouse_ev(QEvent.Type.GraphicsSceneMousePress, e_pt, e_pt))
    area.mouseMoveEvent(
        _mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            QPointF(196.0, 90.0),
            QPointF(196.0, 90.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs(area.scene_content_rect().right() - neighbor.left()) < 1e-6

    # LINE vertex Shift snap
    ln = TransformableAnnotationItem(
        14,
        AnnotationSpec(
            page_number=1,
            kind=AnnotationKind.LINE,
            points=(Point2D(50.0, 90.0), Point2D(150.0, 90.0)),
            color=(0.8, 0.1, 0.1),
        ),
    )
    ln.set_interaction_callbacks(cb)
    ln.setSelected(True)
    ln.mousePressEvent(
        _mouse_ev(QEvent.Type.GraphicsSceneMousePress, QPointF(150.0, 90.0), QPointF(150.0, 90.0))
    )
    ln.mouseMoveEvent(
        _mouse_ev(
            QEvent.Type.GraphicsSceneMouseMove,
            QPointF(196.0, 53.0),
            QPointF(196.0, 53.0),
            modifiers=Qt.KeyboardModifier.ShiftModifier,
        )
    )
    assert abs(ln.spec.points[1].x - 200.0) < 1e-6
    assert abs(ln.spec.points[1].y - 50.0) < 1e-6
