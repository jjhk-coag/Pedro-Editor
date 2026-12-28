"""Interactive transform handles and selectable overlay items for the Pedro-Editor canvas."""

from __future__ import annotations

import math
from dataclasses import replace
from enum import StrEnum

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QGraphicsObject,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
    QWidget,
)

from pedro_editor.core.measure import MeasurementKind, MeasurementSpec, evaluate_measurement
from pedro_editor.core.stamps import StampSpec, render_stamp_image

STAMP_PREVIEW_DPI = 144
_HANDLE_HALF = 4.5
_HANDLE_HIT_HALF = 7.0
_ROTATE_OFFSET = 24.0
_ROTATE_RADIUS = 5.5
_MIN_STAMP_W = 16.0
_MIN_STAMP_H = 12.0


class HandleRole(StrEnum):
    """Identifier for the 8 resize handles and top rotation handle."""

    NW = "nw"
    N = "n"
    NE = "ne"
    E = "e"
    SE = "se"
    S = "s"
    SW = "sw"
    W = "w"
    ROTATE = "rotate"


_RESIZE_ROLES: tuple[HandleRole, ...] = (
    HandleRole.NW,
    HandleRole.N,
    HandleRole.NE,
    HandleRole.E,
    HandleRole.SE,
    HandleRole.S,
    HandleRole.SW,
    HandleRole.W,
)

_HANDLE_CURSORS: dict[HandleRole, Qt.CursorShape] = {
    HandleRole.NW: Qt.CursorShape.SizeFDiagCursor,
    HandleRole.SE: Qt.CursorShape.SizeFDiagCursor,
    HandleRole.NE: Qt.CursorShape.SizeBDiagCursor,
    HandleRole.SW: Qt.CursorShape.SizeBDiagCursor,
    HandleRole.N: Qt.CursorShape.SizeVerCursor,
    HandleRole.S: Qt.CursorShape.SizeVerCursor,
    HandleRole.E: Qt.CursorShape.SizeHorCursor,
    HandleRole.W: Qt.CursorShape.SizeHorCursor,
    HandleRole.ROTATE: Qt.CursorShape.CrossCursor,
}


def _normalize_angle(angle_deg: float) -> float:
    """Normalize an angle in degrees into ``(-180.0, 180.0]``."""
    norm = (angle_deg + 180.0) % 360.0 - 180.0
    if norm <= -180.0:
        norm = 180.0
    return norm


def snap_rotation_angle(
    angle_deg: float,
    *,
    shift_held: bool,
    step_deg: float = 30.0,
) -> float:
    """Normalize ``angle_deg`` to ``(-180.0, 180.0]`` and optionally snap to ``step_deg``."""
    norm = _normalize_angle(angle_deg)
    if shift_held and step_deg > 0.0:
        snapped = round(norm / step_deg) * step_deg
        return _normalize_angle(snapped)
    return norm


def compute_resized_local_rect(
    initial_w: float,
    initial_h: float,
    role: HandleRole,
    dx_local: float,
    dy_local: float,
    *,
    keep_aspect: bool,
    min_w: float = _MIN_STAMP_W,
    min_h: float = _MIN_STAMP_H,
) -> tuple[float, float, float, float]:
    """Compute ``(offset_x_local, offset_y_local, new_w, new_h)`` anchored to the opposite side.

    The returned offsets are relative to the item's initial local origin ``(0, 0)``.
    """
    moves_left = role in (HandleRole.NW, HandleRole.W, HandleRole.SW)
    moves_right = role in (HandleRole.NE, HandleRole.E, HandleRole.SE)
    moves_top = role in (HandleRole.NW, HandleRole.N, HandleRole.NE)
    moves_bottom = role in (HandleRole.SW, HandleRole.S, HandleRole.SE)

    left = dx_local if moves_left else 0.0
    right = initial_w + dx_local if moves_right else initial_w
    top = dy_local if moves_top else 0.0
    bottom = initial_h + dy_local if moves_bottom else initial_h

    raw_w = right - left
    raw_h = bottom - top

    if not keep_aspect:
        new_w = max(min_w, raw_w)
        new_h = max(min_h, raw_h)
        offset_x = initial_w - new_w if moves_left else 0.0
        offset_y = initial_h - new_h if moves_top else 0.0
        return (offset_x, offset_y, new_w, new_h)

    aspect = initial_w / initial_h if initial_h > 0.0 else 1.0
    min_scale = max(
        min_w / initial_w if initial_w > 0.0 else 1.0,
        min_h / initial_h if initial_h > 0.0 else 1.0,
    )
    eff_min_w = initial_w * min_scale
    eff_min_h = initial_h * min_scale

    if role in (HandleRole.NW, HandleRole.NE, HandleRole.SE, HandleRole.SW):
        scale_w = raw_w / initial_w if initial_w > 0.0 else 1.0
        scale_h = raw_h / initial_h if initial_h > 0.0 else 1.0
        scale = scale_w if abs(scale_w - 1.0) >= abs(scale_h - 1.0) else scale_h
        scale = max(min_scale, scale)
        new_w = initial_w * scale
        new_h = initial_h * scale
        offset_x = initial_w - new_w if moves_left else 0.0
        offset_y = initial_h - new_h if moves_top else 0.0
        return (offset_x, offset_y, new_w, new_h)

    if role in (HandleRole.N, HandleRole.S):
        new_h = max(eff_min_h, raw_h)
        new_w = new_h * aspect
        offset_x = (initial_w - new_w) * 0.5
        offset_y = initial_h - new_h if moves_top else 0.0
        return (offset_x, offset_y, new_w, new_h)

    if role in (HandleRole.E, HandleRole.W):
        new_w = max(eff_min_w, raw_w)
        new_h = new_w / aspect
        offset_x = initial_w - new_w if moves_left else 0.0
        offset_y = (initial_h - new_h) * 0.5
        return (offset_x, offset_y, new_w, new_h)

    return (0.0, 0.0, max(min_w, initial_w), max(min_h, initial_h))


def _rotate_vec(vx: float, vy: float, angle_deg: float) -> tuple[float, float]:
    """Rotate 2D vector ``(vx, vy)`` clockwise by ``angle_deg`` (Qt screen coordinates)."""
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    return (vx * cos_a - vy * sin_a, vx * sin_a + vy * cos_a)


def _pil_rgba_to_qpixmap(img: Image.Image) -> QPixmap:
    """Convert a Pillow image safely into an owned ``QPixmap``."""
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(
        data,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QImage.Format.Format_RGBA8888,
    )
    return QPixmap.fromImage(qimg.copy())


def _stamp_appearance_key(spec: StampSpec) -> tuple[object, ...]:
    """Key capturing visual content properties that require re-rendering the stamp pixmap."""
    return (
        spec.kind,
        spec.preset,
        spec.lang,
        spec.text,
        spec.subtitle,
        spec.include_date,
        spec.date_str,
        spec.signer,
        spec.color,
        str(spec.image_path) if spec.image_path is not None else None,
        spec.placement.opacity,
    )


class TransformableStampItem(QGraphicsObject):
    """Selectable, movable, resizable, and rotatable stamp overlay item."""

    spec_changed = Signal(int, object)
    edit_requested = Signal(str, int)

    def __init__(
        self,
        uid: int,
        spec: StampSpec,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._uid = uid
        self._spec = spec
        self._width = float(spec.placement.width)
        self._height = float(spec.placement.height)
        self._appearance_key = _stamp_appearance_key(spec)
        self._pixmap = self._render_base_pixmap(spec)

        self._active_handle: HandleRole | None = None
        self._dragging_body: bool = False
        self._drag_start_scene = QPointF()
        self._initial_pos = QPointF()
        self._initial_w = self._width
        self._initial_h = self._height
        self._initial_center_scene = QPointF()
        self._initial_rotation = float(spec.placement.rotation)
        self._spec_dirty_during_drag = False

        self.setFlags(
            QGraphicsObject.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsObject.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(20.0)
        self.setData(0, ("stamp", uid))
        self._apply_geometry(
            spec.placement.x,
            spec.placement.y,
            self._width,
            self._height,
            spec.placement.rotation,
        )

    @property
    def uid(self) -> int:
        """Stable session UID for this stamp."""
        return self._uid

    @property
    def spec(self) -> StampSpec:
        """Current stamp specification reflecting interactive transforms."""
        return self._spec

    def _render_base_pixmap(self, spec: StampSpec) -> QPixmap:
        unrotated_placement = replace(spec.placement, rotation=0.0)
        unrotated_spec = replace(spec, placement=unrotated_placement)
        rendered = render_stamp_image(unrotated_spec, dpi=STAMP_PREVIEW_DPI)
        return _pil_rgba_to_qpixmap(rendered)

    def _apply_geometry(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        rotation: float,
    ) -> None:
        self.prepareGeometryChange()
        self._width = w
        self._height = h
        self.setTransformOriginPoint(w / 2.0, h / 2.0)
        self.setPos(x, y)
        self.setRotation(rotation)
        self.update()

    def _handle_center(self, role: HandleRole) -> QPointF:
        w, h = self._width, self._height
        if role is HandleRole.NW:
            return QPointF(0.0, 0.0)
        if role is HandleRole.N:
            return QPointF(w / 2.0, 0.0)
        if role is HandleRole.NE:
            return QPointF(w, 0.0)
        if role is HandleRole.E:
            return QPointF(w, h / 2.0)
        if role is HandleRole.SE:
            return QPointF(w, h)
        if role is HandleRole.S:
            return QPointF(w / 2.0, h)
        if role is HandleRole.SW:
            return QPointF(0.0, h)
        if role is HandleRole.W:
            return QPointF(0.0, h / 2.0)
        return QPointF(w / 2.0, -_ROTATE_OFFSET)

    def _hit_test_handle(self, local_pos: QPointF) -> HandleRole | None:
        if not self.isSelected():
            return None
        rot_center = self._handle_center(HandleRole.ROTATE)
        if math.hypot(local_pos.x() - rot_center.x(), local_pos.y() - rot_center.y()) <= (
            _ROTATE_RADIUS + 4.0
        ):
            return HandleRole.ROTATE
        for role in _RESIZE_ROLES:
            hc = self._handle_center(role)
            if (
                abs(local_pos.x() - hc.x()) <= _HANDLE_HIT_HALF
                and abs(local_pos.y() - hc.y()) <= _HANDLE_HIT_HALF
            ):
                return role
        return None

    def update_spec(self, new_spec: StampSpec) -> None:
        """Update appearance, size, rotation, and position from ``new_spec``."""
        new_key = _stamp_appearance_key(new_spec)
        if new_key != self._appearance_key:
            self._pixmap = self._render_base_pixmap(new_spec)
            self._appearance_key = new_key
        self._spec = new_spec
        self._apply_geometry(
            new_spec.placement.x,
            new_spec.placement.y,
            float(new_spec.placement.width),
            float(new_spec.placement.height),
            float(new_spec.placement.rotation),
        )

    def boundingRect(self) -> QRectF:  # noqa: N802
        """Return item bounds padded to include selection handles and rotate stem."""
        pad_side = _HANDLE_HIT_HALF + 6.0
        pad_top = _ROTATE_OFFSET + _ROTATE_RADIUS + 8.0
        return QRectF(
            -pad_side,
            -pad_top,
            self._width + pad_side * 2.0,
            self._height + pad_top + pad_side,
        )

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        """Paint the unrotated base stamp pixmap and, when selected, transform handles."""
        _ = (option, widget)
        target = QRectF(0.0, 0.0, self._width, self._height)
        if not self._pixmap.isNull():
            painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))

        if self.isSelected():
            border_pen = QPen(QColor(25, 118, 210), 1.4, Qt.PenStyle.DashLine)
            border_pen.setCosmetic(True)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(target)

            stem_pen = QPen(QColor(25, 118, 210), 1.2)
            stem_pen.setCosmetic(True)
            painter.setPen(stem_pen)
            top_mid = QPointF(self._width / 2.0, 0.0)
            rot_pt = self._handle_center(HandleRole.ROTATE)
            painter.drawLine(top_mid, rot_pt)

            handle_pen = QPen(QColor(25, 118, 210), 1.2)
            handle_pen.setCosmetic(True)
            handle_brush = QBrush(QColor(255, 255, 255))
            painter.setPen(handle_pen)
            painter.setBrush(handle_brush)

            for role in _RESIZE_ROLES:
                hc = self._handle_center(role)
                rect = QRectF(
                    hc.x() - _HANDLE_HALF,
                    hc.y() - _HANDLE_HALF,
                    _HANDLE_HALF * 2.0,
                    _HANDLE_HALF * 2.0,
                )
                painter.drawRect(rect)

            painter.setBrush(QBrush(QColor(25, 118, 210)))
            painter.drawEllipse(rot_pt, _ROTATE_RADIUS, _ROTATE_RADIUS)

    def hoverMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Update cursor shape based on hovered handle."""
        role = self._hit_test_handle(event.pos())
        if role is not None:
            self.setCursor(_HANDLE_CURSORS[role])
        elif self.isSelected():
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Begin handle resize, rotation, or body move interaction."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        role = self._hit_test_handle(event.pos())
        self._drag_start_scene = event.scenePos()
        self._initial_pos = self.pos()
        self._initial_w = self._width
        self._initial_h = self._height
        self._initial_rotation = float(self.rotation())
        self._initial_center_scene = QPointF(
            self._initial_pos.x() + self._initial_w / 2.0,
            self._initial_pos.y() + self._initial_h / 2.0,
        )
        self._spec_dirty_during_drag = False

        if role is not None:
            self._active_handle = role
            self._dragging_body = False
            event.accept()
            return

        self._active_handle = None
        self._dragging_body = True
        self.setSelected(True)
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Apply live drag, resize, or rotation transform."""
        if self._active_handle is None and not self._dragging_body:
            super().mouseMoveEvent(event)
            return

        scene_pos = event.scenePos()
        shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)

        if self._dragging_body:
            delta = scene_pos - self._drag_start_scene
            new_x = self._initial_pos.x() + delta.x()
            new_y = self._initial_pos.y() + delta.y()
            self.setPos(new_x, new_y)
            self._spec = replace(
                self._spec,
                placement=replace(self._spec.placement, x=new_x, y=new_y),
            )
            self._spec_dirty_during_drag = True
            event.accept()
            return

        if self._active_handle is HandleRole.ROTATE:
            cx = self._initial_center_scene.x()
            cy = self._initial_center_scene.y()
            angle_deg = math.degrees(math.atan2(scene_pos.y() - cy, scene_pos.x() - cx)) + 90.0
            final_angle = snap_rotation_angle(angle_deg, shift_held=shift_held, step_deg=30.0)
            self.setRotation(final_angle)
            self._spec = replace(
                self._spec,
                placement=replace(self._spec.placement, rotation=final_angle),
            )
            self._spec_dirty_during_drag = True
            event.accept()
            return

        # Resize handle drag with anchored opposite corner/edge.
        dx_scene = scene_pos.x() - self._drag_start_scene.x()
        dy_scene = scene_pos.y() - self._drag_start_scene.y()
        dx_local, dy_local = _rotate_vec(dx_scene, dy_scene, -self._initial_rotation)
        off_x, off_y, new_w, new_h = compute_resized_local_rect(
            self._initial_w,
            self._initial_h,
            self._active_handle,
            dx_local,
            dy_local,
            keep_aspect=shift_held,
            min_w=_MIN_STAMP_W,
            min_h=_MIN_STAMP_H,
        )

        # Shift center in local coordinates, then rotate back into scene space so the
        # opposite corner/edge remains visually pinned even when rotated.
        dcx_local = off_x + (new_w - self._initial_w) * 0.5
        dcy_local = off_y + (new_h - self._initial_h) * 0.5
        dcx_scene, dcy_scene = _rotate_vec(dcx_local, dcy_local, self._initial_rotation)
        new_center_x = self._initial_center_scene.x() + dcx_scene
        new_center_y = self._initial_center_scene.y() + dcy_scene
        new_x = new_center_x - new_w * 0.5
        new_y = new_center_y - new_h * 0.5

        self._apply_geometry(new_x, new_y, new_w, new_h, self._initial_rotation)
        self._spec = replace(
            self._spec,
            placement=replace(
                self._spec.placement,
                x=new_x,
                y=new_y,
                width=new_w,
                height=new_h,
            ),
        )
        self._spec_dirty_during_drag = True
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Finalize drag interaction and emit ``spec_changed`` if modified."""
        was_active = self._active_handle is not None or self._dragging_body
        self._active_handle = None
        self._dragging_body = False
        if was_active:
            if self._spec_dirty_during_drag:
                self._spec_dirty_during_drag = False
                self.spec_changed.emit(self._uid, self._spec)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Emit ``edit_requested`` so the viewer can open the stamp editor dialog."""
        self.edit_requested.emit("stamp", self._uid)
        event.accept()


class SelectableMeasurementItem(QGraphicsObject):
    """Selectable measurement overlay item with generous hit-testing and double-click edit."""

    edit_requested = Signal(str, int)

    def __init__(
        self,
        uid: int,
        spec: MeasurementSpec,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._uid = uid
        self._spec = spec
        self._label_text = ""
        self._label_rect = QRectF()
        self._geometry_path = QPainterPath()
        self._bounds = QRectF()
        self._font = QFont()
        self._font.setPointSize(9)
        self._font.setBold(True)

        self.setFlag(QGraphicsObject.GraphicsItemFlag.ItemIsSelectable, True)
        self.setZValue(15.0)
        self.setData(0, ("measurement", uid))
        self._rebuild_geometry()

    @property
    def uid(self) -> int:
        """Stable session UID for this measurement."""
        return self._uid

    @property
    def spec(self) -> MeasurementSpec:
        """Current measurement specification."""
        return self._spec

    def _anchor_point(self) -> QPointF:
        pts = self._spec.points
        if self._spec.kind is MeasurementKind.DISTANCE:
            return QPointF(0.5 * (pts[0].x + pts[1].x), 0.5 * (pts[0].y + pts[1].y))
        if self._spec.kind is MeasurementKind.POLYLINE:
            mid = pts[len(pts) // 2]
            return QPointF(mid.x, mid.y)
        cx = sum(p.x for p in pts) / len(pts)
        cy = sum(p.y for p in pts) / len(pts)
        return QPointF(cx, cy)

    def _rebuild_geometry(self) -> None:
        self.prepareGeometryChange()
        spec = self._spec
        pts = spec.points

        path = QPainterPath(QPointF(pts[0].x, pts[0].y))
        for pt in pts[1:]:
            path.lineTo(pt.x, pt.y)
        if spec.kind is MeasurementKind.AREA:
            path.closeSubpath()
        self._geometry_path = path

        value = evaluate_measurement(spec)
        self._label_text = (
            spec.label_override if spec.label_override is not None else value.formatted
        )

        fm = QFontMetricsF(self._font)
        tw = fm.horizontalAdvance(self._label_text)
        th = fm.height()
        pad_x, pad_y = 5.0, 2.5
        anchor = self._anchor_point()
        self._label_rect = QRectF(
            anchor.x() - tw * 0.5 - pad_x,
            anchor.y() - th - 6.0 - pad_y,
            tw + pad_x * 2.0,
            th + pad_y * 2.0,
        )

        bounds = path.boundingRect().united(self._label_rect)
        pad = max(8.0, spec.line_width + 6.0)
        self._bounds = bounds.adjusted(-pad, -pad, pad, pad)
        self.update()

    def update_spec(self, new_spec: MeasurementSpec) -> None:
        """Update geometry, color, line width, unit, calibration, and label from ``new_spec``."""
        self._spec = new_spec
        self._rebuild_geometry()

    def boundingRect(self) -> QRectF:  # noqa: N802
        """Return bounds covering the measurement geometry, vertex markers, and label."""
        return self._bounds

    def shape(self) -> QPainterPath:  # noqa: N802
        """Return a widened stroke path plus label rect for effortless clicking."""
        stroker = QPainterPathStroker()
        stroker.setWidth(max(10.0, self._spec.line_width + 8.0))
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        hit = stroker.createStroke(self._geometry_path)
        hit.addRect(self._label_rect)
        if self._spec.kind is MeasurementKind.AREA:
            hit.addPath(self._geometry_path)
        return hit

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        """Paint geometry, vertex dots, and label callout with selection highlight."""
        _ = (option, widget)
        spec = self._spec
        r, g, b = (round(c * 255) for c in spec.color)
        stroke_color = QColor(r, g, b)
        selected = self.isSelected()

        if selected:
            glow_pen = QPen(QColor(25, 118, 210, 140), spec.line_width + 4.0)
            glow_pen.setCosmetic(True)
            glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            glow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(glow_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self._geometry_path)

        pen = QPen(stroke_color, spec.line_width + (0.8 if selected else 0.0))
        pen.setCosmetic(True)
        painter.setPen(pen)

        if spec.kind is MeasurementKind.AREA:
            poly = QPolygonF([QPointF(p.x, p.y) for p in spec.points])
            painter.setBrush(QBrush(QColor(r, g, b, 72 if selected else 56)))
            painter.drawPolygon(poly)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self._geometry_path)

        # Vertex markers
        marker_pen = QPen(QColor(255, 255, 255), 1.0)
        marker_pen.setCosmetic(True)
        painter.setPen(marker_pen)
        painter.setBrush(QBrush(stroke_color))
        radius = 3.8 if selected else 3.0
        for pt in spec.points:
            painter.drawEllipse(QPointF(pt.x, pt.y), radius, radius)

        # Label callout
        bg_pen = QPen(QColor(25, 118, 210) if selected else stroke_color, 1.6 if selected else 1.0)
        bg_pen.setCosmetic(True)
        painter.setPen(bg_pen)
        painter.setBrush(QBrush(QColor(255, 255, 240, 238)))
        painter.drawRect(self._label_rect)

        painter.setFont(self._font)
        painter.setPen(QPen(stroke_color))
        painter.drawText(self._label_rect, Qt.AlignmentFlag.AlignCenter, self._label_text)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Emit ``edit_requested`` so the viewer can open the measurement editor dialog."""
        self.edit_requested.emit("measurement", self._uid)
        event.accept()
