"""Interactive transform handles and selectable overlay items for the Pedro-Editor canvas."""

from __future__ import annotations

import contextlib
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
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
    QTextDocument,
    QTextOption,
)
from PySide6.QtWidgets import (
    QGraphicsObject,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
    QWidget,
)

from pedro_editor.core.annotations import (
    AnnotationKind,
    AnnotationSpec,
    TextAlign,
    build_revision_cloud_points,
    effective_line_caps,
    regular_polygon_points,
)
from pedro_editor.core.measure import (
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    LineEndStyle,
    LineStyle,
    MeasurementKind,
    MeasurementSpec,
    Point2D,
    effective_label_rotation_deg,
    evaluate_measurement,
)
from pedro_editor.core.redaction import RedactionBox
from pedro_editor.core.stamps import StampSpec, render_stamp_image

STAMP_PREVIEW_DPI = 144
_HANDLE_HALF = 5.0
_HANDLE_OUTSET = 5.5
_HANDLE_HIT_HALF = 12.0
_HANDLE_FILL_ALPHA = 115
_HANDLE_HOVER_ALPHA = 165
_HANDLE_STROKE_ALPHA = 215
_HANDLE_HOVER_STROKE_ALPHA = 240
_ROTATE_OFFSET = 26.0
_ROTATE_RADIUS = 6.0
_ROTATE_HIT_RADIUS = 13.0
_LABEL_ROTATE_OFFSET = 14.0
_LABEL_ROTATE_RADIUS = 4.2
_LABEL_ROTATE_HIT_RADIUS = 9.0
_LABEL_HALO_PAD = 2.0
_MIN_STAMP_W = 16.0
_MIN_STAMP_H = 12.0
DEFAULT_GRID_STEP_PT = 10.0

_HANDLE_NORMALS: dict[str, tuple[float, float]] = {
    "nw": (-1.0, -1.0),
    "n": (0.0, -1.0),
    "ne": (1.0, -1.0),
    "e": (1.0, 0.0),
    "se": (1.0, 1.0),
    "s": (0.0, 1.0),
    "sw": (-1.0, 1.0),
    "w": (-1.0, 0.0),
}


class GridSnapMode(StrEnum):
    """Grid snapping frame used when holding Ctrl while translating objects."""

    OBJECT = "object"
    GLOBAL = "global"


@dataclass
class InteractionCallbacks:
    """Optional canvas callbacks for grid/edge snapping, guide lines, and live HUD."""

    get_grid_mode: Callable[[], GridSnapMode] | None = None
    get_other_rects: Callable[[str, int, int | None], list[QRectF]] | None = None
    show_guides: Callable[[list[tuple[QPointF, QPointF]], QColor], None] | None = None
    clear_guides: Callable[[], None] | None = None
    show_hud: Callable[[QPointF, str], None] | None = None
    hide_hud: Callable[[], None] | None = None
    preview_group_delta: Callable[[int, str, int, float, float], None] | None = None
    clear_group_delta: Callable[[int], None] | None = None


def _build_grid_guides(
    origin: QPointF,
    angle_deg: float,
    *,
    half_len: float = 180.0,
) -> list[tuple[QPointF, QPointF]]:
    """Build subtle parallel and perpendicular guide lines passing through ``origin``."""
    ux, uy = _rotate_vec(half_len, 0.0, angle_deg)
    vx, vy = _rotate_vec(0.0, half_len, angle_deg)
    return [
        (QPointF(origin.x() - ux, origin.y() - uy), QPointF(origin.x() + ux, origin.y() + uy)),
        (QPointF(origin.x() - vx, origin.y() - vy), QPointF(origin.x() + vx, origin.y() + vy)),
    ]


def snap_translation_to_grid(
    initial_origin: tuple[float, float],
    dx: float,
    dy: float,
    *,
    angle_deg: float,
    mode: GridSnapMode,
    step: float = DEFAULT_GRID_STEP_PT,
) -> tuple[float, float]:
    """Snap a translation delta ``(dx, dy)`` to a global or object-rotated grid."""
    if step <= 0.0:
        return (dx, dy)
    if mode is GridSnapMode.GLOBAL:
        tx = initial_origin[0] + dx
        ty = initial_origin[1] + dy
        snapped_x = round(tx / step) * step
        snapped_y = round(ty / step) * step
        return (snapped_x - initial_origin[0], snapped_y - initial_origin[1])
    u, v = _rotate_vec(dx, dy, -angle_deg)
    u_s = round(u / step) * step
    v_s = round(v / step) * step
    return _rotate_vec(u_s, v_s, angle_deg)


def snap_rect_to_edges(
    moving_rect: QRectF,
    other_rects: Sequence[QRectF],
    *,
    threshold: float,
) -> tuple[float, float, list[tuple[QPointF, QPointF]]]:
    """Snap ``moving_rect`` edges to nearby ``other_rects`` edges and return guide segments."""
    best_dx: float | None = None
    best_x_guide: tuple[QPointF, QPointF] | None = None
    best_dy: float | None = None
    best_y_guide: tuple[QPointF, QPointF] | None = None

    m_l, m_r = moving_rect.left(), moving_rect.right()
    m_t, m_b = moving_rect.top(), moving_rect.bottom()

    for other in other_rects:
        o_l, o_r = other.left(), other.right()
        o_t, o_b = other.top(), other.bottom()

        for cand_dx, snap_x in (
            (o_r - m_l, o_r),
            (o_l - m_r, o_l),
            (o_l - m_l, o_l),
            (o_r - m_r, o_r),
        ):
            if abs(cand_dx) <= threshold and (best_dx is None or abs(cand_dx) < abs(best_dx)):
                best_dx = cand_dx
                top_y = min(m_t, o_t) - 8.0
                bot_y = max(m_b, o_b) + 8.0
                best_x_guide = (QPointF(snap_x, top_y), QPointF(snap_x, bot_y))

        for cand_dy, snap_y in (
            (o_b - m_t, o_b),
            (o_t - m_b, o_t),
            (o_t - m_t, o_t),
            (o_b - m_b, o_b),
        ):
            if abs(cand_dy) <= threshold and (best_dy is None or abs(cand_dy) < abs(best_dy)):
                best_dy = cand_dy
                left_x = min(m_l, o_l) - 8.0
                right_x = max(m_r, o_r) + 8.0
                best_y_guide = (QPointF(left_x, snap_y), QPointF(right_x, snap_y))

    guides: list[tuple[QPointF, QPointF]] = []
    if best_x_guide is not None:
        guides.append(best_x_guide)
    if best_y_guide is not None:
        guides.append(best_y_guide)
    return (best_dx or 0.0, best_dy or 0.0, guides)


def snap_resize_edges(
    cand_rect: QRectF,
    role: HandleRole,
    other_rects: Sequence[QRectF],
    *,
    threshold: float,
) -> tuple[float, float, list[tuple[QPointF, QPointF]]]:
    """Snap only the moving edge(s) of ``cand_rect`` for ``role`` flush to ``other_rects``."""
    moves_left = role in (HandleRole.NW, HandleRole.W, HandleRole.SW)
    moves_right = role in (HandleRole.NE, HandleRole.E, HandleRole.SE)
    moves_top = role in (HandleRole.NW, HandleRole.N, HandleRole.NE)
    moves_bottom = role in (HandleRole.SW, HandleRole.S, HandleRole.SE)

    best_dx: float | None = None
    best_x_guide: tuple[QPointF, QPointF] | None = None
    best_dy: float | None = None
    best_y_guide: tuple[QPointF, QPointF] | None = None

    c_l, c_r = cand_rect.left(), cand_rect.right()
    c_t, c_b = cand_rect.top(), cand_rect.bottom()

    for other in other_rects:
        o_l, o_r = other.left(), other.right()
        o_t, o_b = other.top(), other.bottom()
        x_cands: list[tuple[float, float]] = []
        if moves_left:
            x_cands.extend(((o_r - c_l, o_r), (o_l - c_l, o_l)))
        if moves_right:
            x_cands.extend(((o_l - c_r, o_l), (o_r - c_r, o_r)))
        for cand_dx, snap_x in x_cands:
            if abs(cand_dx) <= threshold and (best_dx is None or abs(cand_dx) < abs(best_dx)):
                best_dx = cand_dx
                best_x_guide = (
                    QPointF(snap_x, min(c_t, o_t) - 8.0),
                    QPointF(snap_x, max(c_b, o_b) + 8.0),
                )

        y_cands: list[tuple[float, float]] = []
        if moves_top:
            y_cands.extend(((o_b - c_t, o_b), (o_t - c_t, o_t)))
        if moves_bottom:
            y_cands.extend(((o_t - c_b, o_t), (o_b - c_b, o_b)))
        for cand_dy, snap_y in y_cands:
            if abs(cand_dy) <= threshold and (best_dy is None or abs(cand_dy) < abs(best_dy)):
                best_dy = cand_dy
                best_y_guide = (
                    QPointF(min(c_l, o_l) - 8.0, snap_y),
                    QPointF(max(c_r, o_r) + 8.0, snap_y),
                )

    guides: list[tuple[QPointF, QPointF]] = []
    if best_x_guide is not None:
        guides.append(best_x_guide)
    if best_y_guide is not None:
        guides.append(best_y_guide)
    return (best_dx or 0.0, best_dy or 0.0, guides)


def snap_point_to_rects(
    pt: Point2D,
    other_rects: Sequence[QRectF],
    *,
    threshold: float,
) -> tuple[Point2D, list[tuple[QPointF, QPointF]]]:
    """Snap a dragged vertex ``pt`` to nearby horizontal/vertical edges of ``other_rects``."""
    best_dx: float | None = None
    best_x_guide: tuple[QPointF, QPointF] | None = None
    best_dy: float | None = None
    best_y_guide: tuple[QPointF, QPointF] | None = None

    for other in other_rects:
        o_l, o_r = other.left(), other.right()
        o_t, o_b = other.top(), other.bottom()
        for snap_x in (o_l, o_r):
            cand_dx = snap_x - pt.x
            if abs(cand_dx) <= threshold and (best_dx is None or abs(cand_dx) < abs(best_dx)):
                best_dx = cand_dx
                best_x_guide = (
                    QPointF(snap_x, min(pt.y, o_t) - 8.0),
                    QPointF(snap_x, max(pt.y, o_b) + 8.0),
                )
        for snap_y in (o_t, o_b):
            cand_dy = snap_y - pt.y
            if abs(cand_dy) <= threshold and (best_dy is None or abs(cand_dy) < abs(best_dy)):
                best_dy = cand_dy
                best_y_guide = (
                    QPointF(min(pt.x, o_l) - 8.0, snap_y),
                    QPointF(max(pt.x, o_r) + 8.0, snap_y),
                )

    guides: list[tuple[QPointF, QPointF]] = []
    if best_x_guide is not None:
        guides.append(best_x_guide)
    if best_y_guide is not None:
        guides.append(best_y_guide)
    return (Point2D(pt.x + (best_dx or 0.0), pt.y + (best_dy or 0.0)), guides)


def _snap_resize_rect_to_step(
    x: float,
    y: float,
    w: float,
    h: float,
    role: HandleRole,
    step: float = DEFAULT_GRID_STEP_PT,
    min_w: float = 16.0,
    min_h: float = 10.0,
) -> tuple[float, float, float, float]:
    """Snap resized dimensions to ``step`` pt while keeping the opposite edge pinned."""
    if step <= 0.0:
        return (x, y, w, h)
    snapped_w = max(min_w, round(w / step) * step)
    snapped_h = max(min_h, round(h / step) * step)
    if role in (HandleRole.NW, HandleRole.W, HandleRole.SW):
        x = (x + w) - snapped_w
    if role in (HandleRole.NW, HandleRole.N, HandleRole.NE):
        y = (y + h) - snapped_h
    return (x, y, snapped_w, snapped_h)


def _measurement_base_angle_deg(points: tuple[Point2D, ...]) -> float:
    """Return orientation angle of the primary segment of a measurement."""
    for i in range(len(points) - 1):
        dx = points[i + 1].x - points[i].x
        dy = points[i + 1].y - points[i].y
        if math.hypot(dx, dy) > 1e-6:
            return math.degrees(math.atan2(dy, dx))
    return 0.0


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
    step_deg: float = 10.0,
) -> float:
    """Normalize ``angle_deg`` to ``(-180.0, 180.0]`` and optionally snap to ``step_deg``."""
    norm = _normalize_angle(angle_deg)
    if shift_held and step_deg > 0.0:
        snapped = round(norm / step_deg) * step_deg
        return _normalize_angle(snapped)
    return norm


def compute_rotation_angles(
    initial_global_angle: float,
    raw_delta_deg: float,
    *,
    shift_held: bool,
    ctrl_held: bool,
    step_deg: float = 10.0,
) -> tuple[float, float]:
    """Return ``(final_global_angle, applied_delta_deg)`` with Shift/Ctrl snapping.

    - ``ctrl_held`` snaps the resulting *global* angle to multiples of ``step_deg``
      (takes precedence if both modifiers are pressed).
    - ``shift_held`` snaps the *relative* rotation delta from ``initial_global_angle``
      to multiples of ``step_deg``.
    """
    if step_deg > 0.0 and ctrl_held:
        snapped_global = _normalize_angle(
            round((initial_global_angle + raw_delta_deg) / step_deg) * step_deg
        )
        applied_delta = _normalize_angle(snapped_global - initial_global_angle)
        return (snapped_global, applied_delta)
    if step_deg > 0.0 and shift_held:
        applied_delta = _normalize_angle(round(raw_delta_deg / step_deg) * step_deg)
        final_global = _normalize_angle(initial_global_angle + applied_delta)
        return (final_global, applied_delta)
    applied_delta = _normalize_angle(raw_delta_deg)
    final_global = _normalize_angle(initial_global_angle + applied_delta)
    return (final_global, applied_delta)


_RESIZE_ROLE_MAP: dict[str, HandleRole] = {
    "nw": HandleRole.NW,
    "n": HandleRole.N,
    "ne": HandleRole.NE,
    "e": HandleRole.E,
    "se": HandleRole.SE,
    "s": HandleRole.S,
    "sw": HandleRole.SW,
    "w": HandleRole.W,
}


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


def translate_points(
    points: tuple[Point2D, ...],
    dx: float,
    dy: float,
) -> tuple[Point2D, ...]:
    """Translate all ``points`` by ``(dx, dy)`` in PDF point coordinates."""
    return tuple(Point2D(p.x + dx, p.y + dy) for p in points)


def rotate_points_around_center(
    points: tuple[Point2D, ...],
    center_x: float,
    center_y: float,
    angle_deg: float,
) -> tuple[Point2D, ...]:
    """Rotate all ``points`` clockwise by ``angle_deg`` around ``(center_x, center_y)``."""
    rotated: list[Point2D] = []
    for pt in points:
        rx, ry = _rotate_vec(pt.x - center_x, pt.y - center_y, angle_deg)
        rotated.append(Point2D(center_x + rx, center_y + ry))
    return tuple(rotated)


def snap_point_to_angle_step(
    anchor: Point2D,
    target: Point2D,
    *,
    ctrl_held: bool,
    step_deg: float = 10.0,
) -> Point2D:
    """Snap vector ``anchor -> target`` to multiples of ``step_deg`` when ``ctrl_held``."""
    if not ctrl_held or step_deg <= 0.0:
        return target
    dx = target.x - anchor.x
    dy = target.y - anchor.y
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return target
    angle_deg = math.degrees(math.atan2(dy, dx))
    snapped_rad = math.radians(round(angle_deg / step_deg) * step_deg)
    return Point2D(
        anchor.x + length * math.cos(snapped_rad),
        anchor.y + length * math.sin(snapped_rad),
    )


def scale_points_in_rect(
    points: tuple[Point2D, ...],
    old_rect: tuple[float, float, float, float],
    new_rect: tuple[float, float, float, float],
) -> tuple[Point2D, ...]:
    """Scale ``points`` proportionally from ``old_rect`` to ``new_rect`` ``(x, y, w, h)``."""
    ox, oy, ow, oh = old_rect
    nx, ny, nw, nh = new_rect
    sx = nw / ow if abs(ow) > 1e-6 else 1.0
    sy = nh / oh if abs(oh) > 1e-6 else 1.0
    return tuple(Point2D(nx + (p.x - ox) * sx, ny + (p.y - oy) * sy) for p in points)


def oriented_segment_outline(
    p0: Point2D,
    p1: Point2D,
    half_width: float,
) -> tuple[Point2D, Point2D, Point2D, Point2D]:
    """Return the 4 corners of a tight rotated rectangle hugging segment ``p0 -> p1``."""
    dx = p1.x - p0.x
    dy = p1.y - p0.y
    length = math.hypot(dx, dy)
    if length < 1e-6:
        ux, uy = 1.0, 0.0
    else:
        ux, uy = dx / length, dy / length
    nx, ny = -uy * half_width, ux * half_width
    return (
        Point2D(p0.x + nx, p0.y + ny),
        Point2D(p1.x + nx, p1.y + ny),
        Point2D(p1.x - nx, p1.y - ny),
        Point2D(p0.x - nx, p0.y - ny),
    )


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


def _unite_path(base: QPainterPath, addition: QPainterPath) -> QPainterPath:
    """Boolean-union ``addition`` into ``base`` so overlaps never create OddEvenFill holes."""
    if addition.isEmpty():
        return base
    if base.isEmpty():
        out = QPainterPath(addition)
        out.setFillRule(Qt.FillRule.WindingFill)
        return out
    merged = base.united(addition)
    merged.setFillRule(Qt.FillRule.WindingFill)
    return merged


def _unite_rect(base: QPainterPath, rect: QRectF) -> QPainterPath:
    sub = QPainterPath()
    sub.addRect(rect)
    return _unite_path(base, sub)


def _unite_ellipse(base: QPainterPath, center: QPointF, rx: float, ry: float) -> QPainterPath:
    sub = QPainterPath()
    sub.addEllipse(center, rx, ry)
    return _unite_path(base, sub)


def _clamp_label_rotation(angle_deg: float) -> float:
    """Normalize and safely clamp a label rotation angle into ``[-180.0, 180.0]``."""
    return max(-180.0, min(180.0, _normalize_angle(angle_deg)))


def _compute_label_rotate_handle(
    label_rect: QRectF,
    eff_angle: float,
    inv: float,
) -> tuple[QPointF, QPointF]:
    """Return ``(stem_base, handle_center)`` directly above a rotated label box."""
    c = label_rect.center()
    base_dist = label_rect.height() * 0.5 + _LABEL_HALO_PAD
    sx, sy = _rotate_vec(0.0, -base_dist, eff_angle)
    handle_dist = base_dist + _LABEL_ROTATE_OFFSET * inv
    hx, hy = _rotate_vec(0.0, -handle_dist, eff_angle)
    return (QPointF(c.x() + sx, c.y() + sy), QPointF(c.x() + hx, c.y() + hy))


def _draw_box_handle(
    painter: QPainter,
    center: QPointF,
    half: float,
    *,
    accent: QColor,
    hover_fill: QColor,
    is_hovered: bool,
    angle_deg: float = 0.0,
) -> None:
    """Draw a semi-transparent square resize handle with crisp thin outline."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(center)
    if abs(angle_deg) > 1e-4:
        painter.rotate(angle_deg)
    stroke_alpha = _HANDLE_HOVER_STROKE_ALPHA if is_hovered else _HANDLE_STROKE_ALPHA
    pen = QPen(
        QColor(accent.red(), accent.green(), accent.blue(), stroke_alpha),
        1.8 if is_hovered else 1.2,
    )
    pen.setCosmetic(True)
    fill = (
        QColor(hover_fill.red(), hover_fill.green(), hover_fill.blue(), _HANDLE_HOVER_ALPHA)
        if is_hovered
        else QColor(255, 255, 255, _HANDLE_FILL_ALPHA)
    )
    painter.setPen(pen)
    painter.setBrush(QBrush(fill))
    painter.drawRect(QRectF(-half, -half, half * 2.0, half * 2.0))
    painter.restore()


def _draw_diamond_handle(
    painter: QPainter,
    center: QPointF,
    half: float,
    *,
    accent: QColor,
    is_hovered: bool,
) -> None:
    """Draw a semi-transparent outward-offset diamond edge handle with crisp outline."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    stroke_alpha = _HANDLE_HOVER_STROKE_ALPHA if is_hovered else _HANDLE_STROKE_ALPHA
    pen = QPen(
        QColor(accent.red(), accent.green(), accent.blue(), stroke_alpha),
        1.8 if is_hovered else 1.2,
    )
    pen.setCosmetic(True)
    fill = (
        QColor(219, 234, 254, _HANDLE_HOVER_ALPHA)
        if is_hovered
        else QColor(230, 244, 255, _HANDLE_FILL_ALPHA)
    )
    painter.setPen(pen)
    painter.setBrush(QBrush(fill))
    diamond = QPolygonF(
        [
            QPointF(center.x(), center.y() - half),
            QPointF(center.x() + half, center.y()),
            QPointF(center.x(), center.y() + half),
            QPointF(center.x() - half, center.y()),
        ]
    )
    painter.drawPolygon(diamond)
    painter.restore()


def _draw_vertex_handle(
    painter: QPainter,
    center: QPointF,
    half: float,
    inv: float,
    *,
    accent: QColor,
    is_hovered: bool,
) -> None:
    """Draw a semi-transparent square-ring vertex handle with a clear unobstructed center."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    outer_rect = QRectF(center.x() - half, center.y() - half, half * 2.0, half * 2.0)
    inner_half = max(1.6 * inv, half * 0.42)
    inner_rect = QRectF(
        center.x() - inner_half,
        center.y() - inner_half,
        inner_half * 2.0,
        inner_half * 2.0,
    )
    ring = QPainterPath()
    ring.setFillRule(Qt.FillRule.OddEvenFill)
    ring.addRect(outer_rect)
    ring.addRect(inner_rect)
    fill = (
        QColor(219, 234, 254, _HANDLE_HOVER_ALPHA)
        if is_hovered
        else QColor(255, 255, 255, _HANDLE_FILL_ALPHA)
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(fill))
    painter.drawPath(ring)

    stroke_alpha = _HANDLE_HOVER_STROKE_ALPHA if is_hovered else _HANDLE_STROKE_ALPHA
    outer_pen = QPen(
        QColor(accent.red(), accent.green(), accent.blue(), stroke_alpha),
        1.8 if is_hovered else 1.2,
    )
    outer_pen.setCosmetic(True)
    painter.setPen(outer_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(outer_rect)

    inner_pen = QPen(QColor(accent.red(), accent.green(), accent.blue(), 145), 0.8)
    inner_pen.setCosmetic(True)
    painter.setPen(inner_pen)
    painter.drawRect(inner_rect)
    painter.restore()


def _draw_rotate_handle(
    painter: QPainter,
    stem_start: QPointF,
    center: QPointF,
    radius: float,
    inv: float,
    *,
    accent: QColor,
    hover_fill: QColor,
    is_hovered: bool,
    draw_arc_hint: bool = False,
) -> None:
    """Draw a semi-transparent circular rotation handle with stem stopping at the rim."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    eff_r = radius + (1.0 * inv if is_hovered else 0.0)
    dx = center.x() - stem_start.x()
    dy = center.y() - stem_start.y()
    seg_len = math.hypot(dx, dy)
    if seg_len > eff_r + 1e-4:
        end_pt = QPointF(
            center.x() - (dx / seg_len) * eff_r,
            center.y() - (dy / seg_len) * eff_r,
        )
        stem_pen = QPen(
            QColor(accent.red(), accent.green(), accent.blue(), _HANDLE_STROKE_ALPHA),
            1.2,
        )
        stem_pen.setCosmetic(True)
        painter.setPen(stem_pen)
        painter.drawLine(stem_start, end_pt)

    stroke_alpha = _HANDLE_HOVER_STROKE_ALPHA if is_hovered else _HANDLE_STROKE_ALPHA
    pen = QPen(
        QColor(accent.red(), accent.green(), accent.blue(), stroke_alpha),
        1.8 if is_hovered else 1.2,
    )
    pen.setCosmetic(True)
    fill = (
        QColor(hover_fill.red(), hover_fill.green(), hover_fill.blue(), _HANDLE_HOVER_ALPHA)
        if is_hovered
        else QColor(accent.red(), accent.green(), accent.blue(), _HANDLE_FILL_ALPHA)
    )
    painter.setPen(pen)
    painter.setBrush(QBrush(fill))
    painter.drawEllipse(center, eff_r, eff_r)

    if draw_arc_hint:
        inner_r = eff_r * 0.55
        arc_pen = QPen(QColor(255, 255, 255, 215), 1.0)
        arc_pen.setCosmetic(True)
        painter.setPen(arc_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        arc_rect = QRectF(
            center.x() - inner_r,
            center.y() - inner_r,
            inner_r * 2.0,
            inner_r * 2.0,
        )
        painter.drawArc(arc_rect, 30 * 16, 250 * 16)
    painter.restore()


def _draw_anchor_handle(
    painter: QPainter,
    center: QPointF,
    half: float,
    inv: float,
    *,
    accent: QColor,
    is_hovered: bool,
) -> None:
    """Draw a semi-transparent circular ring handle for CALLOUT anchor with clear center."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    inner_r = max(1.5 * inv, half * 0.4)
    ring = QPainterPath()
    ring.setFillRule(Qt.FillRule.OddEvenFill)
    ring.addEllipse(center, half, half)
    ring.addEllipse(center, inner_r, inner_r)
    fill = QColor(255, 200, 50, _HANDLE_HOVER_ALPHA if is_hovered else _HANDLE_FILL_ALPHA)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(fill))
    painter.drawPath(ring)

    stroke_alpha = _HANDLE_HOVER_STROKE_ALPHA if is_hovered else _HANDLE_STROKE_ALPHA
    pen = QPen(
        QColor(accent.red(), accent.green(), accent.blue(), stroke_alpha),
        1.8 if is_hovered else 1.2,
    )
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(center, half, half)
    painter.restore()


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
        spec.recolor,
        spec.replace_from_color,
        spec.replace_to_color,
        round(spec.replace_tolerance, 4),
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
        self._view_zoom: float = 1.0
        self._locked: bool = False
        self._group_id: int | None = None
        self._appearance_key = _stamp_appearance_key(spec)
        self._opaque_norm_rect = QRectF(0.0, 0.0, 1.0, 1.0)
        self._pixmap = self._render_base_pixmap(spec)

        self._active_handle: HandleRole | None = None
        self._hovered_handle: HandleRole | None = None
        self._dragging_body: bool = False
        self._drag_start_scene = QPointF()
        self._initial_pos = QPointF()
        self._initial_w = self._width
        self._initial_h = self._height
        self._initial_center_scene = QPointF()
        self._initial_rotation = float(spec.placement.rotation)
        self._initial_pointer_angle = 0.0
        self._initial_spec = spec
        self._callbacks = InteractionCallbacks()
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

    def set_interaction_callbacks(self, callbacks: InteractionCallbacks) -> None:
        self._callbacks = callbacks

    def scene_content_rect(self) -> QRectF:
        """Return tight opaque visual bounding rect in scene coordinates (zero-gap snap)."""
        nr = self._opaque_norm_rect
        tight_local = QRectF(
            nr.x() * self._width,
            nr.y() * self._height,
            nr.width() * self._width,
            nr.height() * self._height,
        )
        return self.mapRectToScene(tight_local)

    def _clear_feedback(self) -> None:
        if self._callbacks.clear_guides is not None:
            self._callbacks.clear_guides()
        if self._callbacks.hide_hud is not None:
            self._callbacks.hide_hud()

    def cancel_active_interaction(self) -> bool:
        """Abort an active drag/resize/rotate and restore the pre-drag spec."""
        if self._active_handle is None and not self._dragging_body:
            return False
        self._active_handle = None
        self._dragging_body = False
        self._spec_dirty_during_drag = False
        self.update_spec(self._initial_spec)
        if self._group_id is not None and self._callbacks.clear_group_delta is not None:
            self._callbacks.clear_group_delta(self._group_id)
        self._clear_feedback()
        with contextlib.suppress(RuntimeError):
            self.ungrabMouse()
        return True

    def _render_base_pixmap(self, spec: StampSpec) -> QPixmap:
        unrotated_placement = replace(spec.placement, rotation=0.0)
        unrotated_spec = replace(spec, placement=unrotated_placement)
        rendered = render_stamp_image(unrotated_spec, dpi=STAMP_PREVIEW_DPI)
        bbox = rendered.getbbox()
        if bbox is not None and rendered.width > 0 and rendered.height > 0:
            x0, y0, x1, y1 = bbox
            self._opaque_norm_rect = QRectF(
                x0 / rendered.width,
                y0 / rendered.height,
                max(1, x1 - x0) / rendered.width,
                max(1, y1 - y0) / rendered.height,
            )
        else:
            self._opaque_norm_rect = QRectF(0.0, 0.0, 1.0, 1.0)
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

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self.update()

    @property
    def locked(self) -> bool:
        return self._locked

    def set_group_id(self, group_id: int | None) -> None:
        self._group_id = group_id
        self.update()

    @property
    def group_id(self) -> int | None:
        return self._group_id

    def set_view_zoom(self, zoom: float) -> None:
        """Update the current view zoom so handles maintain consistent screen-pixel size."""
        clamped = max(0.05, float(zoom))
        if abs(clamped - self._view_zoom) < 1e-6:
            return
        self.prepareGeometryChange()
        self._view_zoom = clamped
        self.update()

    def itemChange(  # noqa: N802
        self,
        change: QGraphicsObject.GraphicsItemChange,
        value: object,
    ) -> object:
        if change == QGraphicsObject.GraphicsItemChange.ItemSelectedHasChanged:
            self.prepareGeometryChange()
            self.update()
        return super().itemChange(change, value)

    def _inv_zoom(self) -> float:
        return 1.0 / self._view_zoom

    def _handle_anchor(self, role: HandleRole) -> QPointF:
        w, h = self._width, self._height
        rot_offset = _ROTATE_OFFSET * self._inv_zoom()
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
        return QPointF(w / 2.0, -rot_offset)

    def _handle_center(self, role: HandleRole) -> QPointF:
        anchor = self._handle_anchor(role)
        if role is HandleRole.ROTATE:
            return anchor
        outset = _HANDLE_OUTSET * self._inv_zoom()
        nx, ny = _HANDLE_NORMALS[role.value]
        return QPointF(anchor.x() + nx * outset, anchor.y() + ny * outset)

    def _hit_test_handle(self, local_pos: QPointF) -> HandleRole | None:
        if not self.isSelected() or self._locked:
            return None
        inv = self._inv_zoom()
        rot_hit = _ROTATE_HIT_RADIUS * inv
        handle_hit = _HANDLE_HIT_HALF * inv
        anchor_hit = (_HANDLE_HALF + 2.0) * inv
        rot_center = self._handle_center(HandleRole.ROTATE)
        if math.hypot(local_pos.x() - rot_center.x(), local_pos.y() - rot_center.y()) <= rot_hit:
            return HandleRole.ROTATE
        best_role: HandleRole | None = None
        best_dist = float("inf")
        for role in _RESIZE_ROLES:
            hc = self._handle_center(role)
            anchor = self._handle_anchor(role)
            in_hc = (
                abs(local_pos.x() - hc.x()) <= handle_hit
                and abs(local_pos.y() - hc.y()) <= handle_hit
            )
            in_anchor = (
                abs(local_pos.x() - anchor.x()) <= anchor_hit
                and abs(local_pos.y() - anchor.y()) <= anchor_hit
            )
            if in_hc or in_anchor:
                dist = min(
                    math.hypot(local_pos.x() - hc.x(), local_pos.y() - hc.y()),
                    math.hypot(local_pos.x() - anchor.x(), local_pos.y() - anchor.y()),
                )
                if dist < best_dist:
                    best_dist = dist
                    best_role = role
        return best_role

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
        """Return item bounds padded to include zoom-compensated handles and rotate stem."""
        inv = self._inv_zoom()
        pad_side = (_HANDLE_OUTSET + _HANDLE_HIT_HALF + 6.0) * inv
        pad_top = (_ROTATE_OFFSET + _ROTATE_HIT_RADIUS + 8.0) * inv
        return QRectF(
            -pad_side,
            -pad_top,
            self._width + pad_side * 2.0,
            self._height + pad_top + pad_side,
        )

    def shape(self) -> QPainterPath:  # noqa: N802
        """Return stamp body path plus handles only while selected."""
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRect(QRectF(0.0, 0.0, self._width, self._height))
        if self.isSelected() and not self._locked:
            inv = self._inv_zoom()
            hit_half = _HANDLE_HIT_HALF * inv
            anchor_hit = (_HANDLE_HALF + 2.0) * inv
            for role in _RESIZE_ROLES:
                hc = self._handle_center(role)
                anchor = self._handle_anchor(role)
                path = _unite_rect(
                    path,
                    QRectF(hc.x() - hit_half, hc.y() - hit_half, hit_half * 2.0, hit_half * 2.0),
                )
                path = _unite_rect(
                    path,
                    QRectF(
                        anchor.x() - anchor_hit,
                        anchor.y() - anchor_hit,
                        anchor_hit * 2.0,
                        anchor_hit * 2.0,
                    ),
                )
            rot_pt = self._handle_center(HandleRole.ROTATE)
            rot_hit = _ROTATE_HIT_RADIUS * inv
            path = _unite_ellipse(path, rot_pt, rot_hit, rot_hit)
        return path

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
            inv = self._inv_zoom()
            handle_half = _HANDLE_HALF * inv
            rotate_radius = _ROTATE_RADIUS * inv

            border_color = QColor(120, 120, 120) if self._locked else QColor(25, 118, 210)
            border_pen = QPen(border_color, 1.4, Qt.PenStyle.DashLine)
            border_pen.setCosmetic(True)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(target)

            if self._locked:
                return

            accent = QColor(25, 118, 210)
            hover_fill = QColor(219, 234, 254)
            stem_start = QPointF(self._width / 2.0, -(_HANDLE_OUTSET + _HANDLE_HALF) * inv)
            rot_pt = self._handle_center(HandleRole.ROTATE)
            _draw_rotate_handle(
                painter,
                stem_start,
                rot_pt,
                rotate_radius,
                inv,
                accent=accent,
                hover_fill=QColor(30, 82, 142),
                is_hovered=self._hovered_handle is HandleRole.ROTATE,
            )

            for role in _RESIZE_ROLES:
                _draw_box_handle(
                    painter,
                    self._handle_center(role),
                    handle_half,
                    accent=accent,
                    hover_fill=hover_fill,
                    is_hovered=self._hovered_handle is role,
                )

    def hoverMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Update cursor shape and handle hover highlight."""
        role = self._hit_test_handle(event.pos())
        if role is not None:
            self.setCursor(_HANDLE_CURSORS[role])
        elif self.isSelected() and not self._locked:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        if role != self._hovered_handle:
            self._hovered_handle = role
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._hovered_handle is not None:
            self._hovered_handle = None
            self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Begin handle resize, rotation, or body move interaction."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if not self.isSelected():
            mods = event.modifiers()
            multi_mod = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            if not (mods & multi_mod):
                scene = self.scene()
                if scene is not None:
                    scene.clearSelection()
            self.setSelected(True)

        if self._locked:
            self._active_handle = None
            self._dragging_body = False
            event.accept()
            return

        role = self._hit_test_handle(event.pos())
        self._drag_start_scene = event.scenePos()
        self._initial_pos = self.pos()
        self._initial_w = self._width
        self._initial_h = self._height
        self._initial_rotation = float(self.rotation())
        self._initial_center_scene = self.mapToScene(
            QPointF(self._width / 2.0, self._height / 2.0)
        )
        self._initial_pointer_angle = math.degrees(
            math.atan2(
                event.scenePos().y() - self._initial_center_scene.y(),
                event.scenePos().x() - self._initial_center_scene.x(),
            )
        )
        self._initial_spec = self._spec
        self._spec_dirty_during_drag = False

        if role is not None:
            self._active_handle = role
            self._dragging_body = False
            event.accept()
            return

        self._active_handle = None
        self._dragging_body = True
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Apply live drag, resize, or rotation transform."""
        if self._active_handle is None and not self._dragging_body:
            super().mouseMoveEvent(event)
            return

        scene_pos = event.scenePos()
        mods = event.modifiers()
        shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl_held = bool(mods & Qt.KeyboardModifier.ControlModifier)

        if self._dragging_body:
            delta = scene_pos - self._drag_start_scene
            dx, dy = float(delta.x()), float(delta.y())
            if ctrl_held:
                mode = (
                    self._callbacks.get_grid_mode()
                    if self._callbacks.get_grid_mode is not None
                    else GridSnapMode.OBJECT
                )
                dx, dy = snap_translation_to_grid(
                    (float(self._initial_pos.x()), float(self._initial_pos.y())),
                    dx,
                    dy,
                    angle_deg=self._initial_rotation,
                    mode=mode,
                    step=DEFAULT_GRID_STEP_PT,
                )
                if self._callbacks.show_guides is not None:
                    guide_angle = self._initial_rotation if mode is GridSnapMode.OBJECT else 0.0
                    center = QPointF(
                        self._initial_center_scene.x() + dx,
                        self._initial_center_scene.y() + dy,
                    )
                    self._callbacks.show_guides(
                        _build_grid_guides(center, guide_angle),
                        QColor(25, 118, 210, 130),
                    )
                if self._callbacks.show_hud is not None:
                    self._callbacks.show_hud(scene_pos, f"Δ {dx:+.0f}, {dy:+.0f} pt")
            elif shift_held and self._callbacks.get_other_rects is not None:
                others = self._callbacks.get_other_rects("stamp", self._uid, self._group_id)
                base_rect = self.scene_content_rect()
                shift_dx = self._initial_pos.x() + dx - self.pos().x()
                shift_dy = self._initial_pos.y() + dy - self.pos().y()
                cand_rect = base_rect.translated(shift_dx, shift_dy)
                sdx, sdy, guides = snap_rect_to_edges(
                    cand_rect, others, threshold=10.0 * self._inv_zoom()
                )
                dx += sdx
                dy += sdy
                if guides:
                    if self._callbacks.show_guides is not None:
                        self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                    if self._callbacks.show_hud is not None:
                        self._callbacks.show_hud(scene_pos, "Snap")
                else:
                    self._clear_feedback()
            else:
                self._clear_feedback()
            new_x = self._initial_pos.x() + dx
            new_y = self._initial_pos.y() + dy
            self.setPos(new_x, new_y)
            self._spec = replace(
                self._spec,
                placement=replace(self._spec.placement, x=new_x, y=new_y),
            )
            if self._group_id is not None and self._callbacks.preview_group_delta is not None:
                self._callbacks.preview_group_delta(self._group_id, "stamp", self._uid, dx, dy)
            self._spec_dirty_during_drag = True
            event.accept()
            return

        if self._active_handle is HandleRole.ROTATE:
            cx = self._initial_center_scene.x()
            cy = self._initial_center_scene.y()
            cur_angle = math.degrees(math.atan2(scene_pos.y() - cy, scene_pos.x() - cx))
            raw_delta = cur_angle - self._initial_pointer_angle
            final_angle, delta_deg = compute_rotation_angles(
                self._initial_rotation,
                raw_delta,
                shift_held=shift_held,
                ctrl_held=ctrl_held,
                step_deg=10.0,
            )
            self.setRotation(final_angle)
            self._spec = replace(
                self._spec,
                placement=replace(self._spec.placement, rotation=final_angle),
            )
            if self._callbacks.show_hud is not None:
                if ctrl_held:
                    hud = f"{final_angle:.1f}° (global)"
                elif shift_held:
                    hud = f"{final_angle:.1f}° (Δ {delta_deg:+.0f}°)"
                else:
                    hud = f"{final_angle:.1f}°"
                self._callbacks.show_hud(scene_pos, hud)
            self._spec_dirty_during_drag = True
            event.accept()
            return

        # Resize handle drag with anchored opposite corner/edge (+ Shift snap / Ctrl 10pt snap).
        dx_scene = scene_pos.x() - self._drag_start_scene.x()
        dy_scene = scene_pos.y() - self._drag_start_scene.y()
        dx_local, dy_local = _rotate_vec(dx_scene, dy_scene, -self._initial_rotation)
        snapped_edge = False
        hud_suffix = ""
        role = self._active_handle

        if (
            shift_held
            and abs(self._initial_rotation) < 0.5
            and self._callbacks.get_other_rects is not None
        ):
            ox0, oy0, ow0, oh0 = compute_resized_local_rect(
                self._initial_w,
                self._initial_h,
                role,
                dx_local,
                dy_local,
                keep_aspect=False,
                min_w=_MIN_STAMP_W,
                min_h=_MIN_STAMP_H,
            )
            cand_x = self._initial_pos.x() + ox0
            cand_y = self._initial_pos.y() + oy0
            nr = self._opaque_norm_rect
            cand_opaque = QRectF(
                cand_x + nr.x() * ow0,
                cand_y + nr.y() * oh0,
                nr.width() * ow0,
                nr.height() * oh0,
            )
            others = self._callbacks.get_other_rects("stamp", self._uid, self._group_id)
            sdx, sdy, guides = snap_resize_edges(
                cand_opaque, role, others, threshold=10.0 * self._inv_zoom()
            )
            if guides:
                snapped_edge = True
                off_x, off_y, new_w, new_h = compute_resized_local_rect(
                    self._initial_w,
                    self._initial_h,
                    role,
                    dx_local + sdx,
                    dy_local + sdy,
                    keep_aspect=False,
                    min_w=_MIN_STAMP_W,
                    min_h=_MIN_STAMP_H,
                )
                if self._callbacks.show_guides is not None:
                    self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                hud_suffix = " (Snap)"
            else:
                self._clear_feedback()
        elif not shift_held:
            self._clear_feedback()

        if not snapped_edge:
            off_x, off_y, new_w, new_h = compute_resized_local_rect(
                self._initial_w,
                self._initial_h,
                role,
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
        if ctrl_held and abs(self._initial_rotation) < 0.5:
            new_x, new_y, new_w, new_h = _snap_resize_rect_to_step(
                new_x,
                new_y,
                new_w,
                new_h,
                role,
                step=DEFAULT_GRID_STEP_PT,
                min_w=_MIN_STAMP_W,
                min_h=_MIN_STAMP_H,
            )
            hud_suffix = " (10 pt)"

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
        if self._callbacks.show_hud is not None:
            self._callbacks.show_hud(scene_pos, f"{new_w:.0f} × {new_h:.0f} pt{hud_suffix}")
        self._spec_dirty_during_drag = True
        event.accept()
        return

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Finalize drag interaction and emit ``spec_changed`` if modified."""
        was_body = self._dragging_body
        was_active = self._active_handle is not None or self._dragging_body
        self._active_handle = None
        self._dragging_body = False
        self._clear_feedback()
        if was_body and self._group_id is not None and self._callbacks.clear_group_delta:
            self._callbacks.clear_group_delta(self._group_id)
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
    """Selectable, movable, vertex-resizable, and rotatable measurement overlay item."""

    edit_requested = Signal(str, int)
    spec_changed = Signal(int, object)
    spec_preview = Signal(int, object)

    def __init__(
        self,
        uid: int,
        spec: MeasurementSpec,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._uid = uid
        self._spec = spec
        self._view_zoom: float = 1.0
        self._locked: bool = False
        self._group_id: int | None = None
        self._label_text = ""
        self._label_rect = QRectF()
        self._geometry_path = QPainterPath()
        self._geom_rect = QRectF()
        self._bounds = QRectF()
        self._font = QFont()
        self._font.setPointSize(9)
        self._font.setBold(True)

        self._active_vertex: int | None = None
        self._active_edge: str | None = None
        self._active_handle: str | None = None
        self._hovered_handle: tuple[str, int] | None = None
        self._rotating: bool = False
        self._rotating_label: bool = False
        self._dragging_body: bool = False
        self._dragging_label: bool = False
        self._drag_start_scene = QPointF()
        self._initial_points: tuple[Point2D, ...] = spec.points
        self._initial_rect_tuple: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._initial_center = QPointF()
        self._initial_rot_angle = 0.0
        self._initial_label_offset: tuple[float, float] = (
            float(spec.label_style.offset_x),
            float(spec.label_style.offset_y),
        )
        self._initial_label_rotation: float = float(spec.label_style.rotation)
        self._initial_label_center = QPointF()
        self._initial_label_pointer_angle: float = 0.0
        self._initial_label_align_angle: float = 0.0
        self._initial_spec = spec
        self._callbacks = InteractionCallbacks()
        self._spec_dirty_during_drag = False

        self.setFlags(
            QGraphicsObject.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsObject.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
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

    def set_interaction_callbacks(self, callbacks: InteractionCallbacks) -> None:
        self._callbacks = callbacks

    def scene_content_rect(self) -> QRectF:
        """Return tight content bounding rect in scene coordinates (excluding handles)."""
        return self.mapRectToScene(self._geom_rect)

    def _clear_feedback(self) -> None:
        if self._callbacks.clear_guides is not None:
            self._callbacks.clear_guides()
        if self._callbacks.hide_hud is not None:
            self._callbacks.hide_hud()

    def cancel_active_interaction(self) -> bool:
        """Abort an active drag/vertex/edge/rotate/label interaction and restore pre-drag spec."""
        if (
            self._active_vertex is None
            and self._active_edge is None
            and self._active_handle is None
            and not self._rotating
            and not self._rotating_label
            and not self._dragging_body
            and not self._dragging_label
        ):
            return False
        self._active_vertex = None
        self._active_edge = None
        self._active_handle = None
        self._rotating = False
        self._rotating_label = False
        self._dragging_body = False
        self._dragging_label = False
        self._spec_dirty_during_drag = False
        self.update_spec(self._initial_spec)
        self.spec_preview.emit(self._uid, self._initial_spec)
        if self._group_id is not None and self._callbacks.clear_group_delta is not None:
            self._callbacks.clear_group_delta(self._group_id)
        self._clear_feedback()
        if self.isSelected() and not self._locked:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        with contextlib.suppress(RuntimeError):
            self.ungrabMouse()
        return True

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self.update()

    @property
    def locked(self) -> bool:
        return self._locked

    def set_group_id(self, group_id: int | None) -> None:
        self._group_id = group_id
        self.update()

    @property
    def group_id(self) -> int | None:
        return self._group_id

    def _supports_edge_stretch(self) -> bool:
        return (
            self._spec.kind is MeasurementKind.AREA
            and self._geom_rect.width() > 2.0
            and self._geom_rect.height() > 2.0
        )

    def _edge_handle_anchor(self, edge: str) -> QPointF:
        r = self._geom_rect
        if edge == "n":
            return QPointF(r.center().x(), r.top())
        if edge == "s":
            return QPointF(r.center().x(), r.bottom())
        if edge == "w":
            return QPointF(r.left(), r.center().y())
        return QPointF(r.right(), r.center().y())

    def _edge_handle_pos(self, edge: str) -> QPointF:
        anchor = self._edge_handle_anchor(edge)
        outset = _HANDLE_OUTSET * self._inv_zoom()
        nx, ny = _HANDLE_NORMALS[edge]
        return QPointF(anchor.x() + nx * outset, anchor.y() + ny * outset)

    def set_view_zoom(self, zoom: float) -> None:
        """Update view zoom so vertex/rotate handles stay visually consistent on screen."""
        clamped = max(0.05, float(zoom))
        if abs(clamped - self._view_zoom) < 1e-6:
            return
        self._view_zoom = clamped
        self._rebuild_geometry()

    def itemChange(  # noqa: N802
        self,
        change: QGraphicsObject.GraphicsItemChange,
        value: object,
    ) -> object:
        if change == QGraphicsObject.GraphicsItemChange.ItemSelectedHasChanged:
            self.prepareGeometryChange()
            self.update()
        return super().itemChange(change, value)

    def _inv_zoom(self) -> float:
        return 1.0 / self._view_zoom

    def _has_label_rotate_handle(self) -> bool:
        return bool(self._label_text) and not self._label_rect.isEmpty()

    def _label_rotate_stem_base(self) -> QPointF:
        stem_base, _ = _compute_label_rotate_handle(
            self._label_rect, self._label_angle_deg(), self._inv_zoom()
        )
        return stem_base

    def _label_rotate_handle_pos(self) -> QPointF:
        _, handle_pos = _compute_label_rotate_handle(
            self._label_rect, self._label_angle_deg(), self._inv_zoom()
        )
        return handle_pos

    def _rotate_handle_pos(self) -> QPointF:
        inv = self._inv_zoom()
        min_sep = (_ROTATE_HIT_RADIUS + _LABEL_ROTATE_HIT_RADIUS + 4.0) * inv
        if self._spec.kind is MeasurementKind.DISTANCE and len(self._spec.points) == 2:
            p0, p1 = self._spec.points
            mx = (p0.x + p1.x) * 0.5
            my = (p0.y + p1.y) * 0.5
            dx, dy = p1.x - p0.x, p1.y - p0.y
            length = math.hypot(dx, dy)
            if length > 1e-6:
                nx, ny = -dy / length, dx / length
                if ny > 0.0:
                    nx, ny = -nx, -ny
            else:
                nx, ny = 0.0, -1.0
            offset = _ROTATE_OFFSET * inv
            ls = self._spec.label_style
            if (
                self._has_label_rotate_handle()
                and math.hypot(ls.offset_x, ls.offset_y) <= _LEADER_THRESHOLD_PT
            ):
                eff_angle = self._label_angle_deg()
                max_proj = 0.0
                for corner in _rotated_rect_polygon(self._label_rect, eff_angle):
                    proj = (corner.x() - mx) * nx + (corner.y() - my) * ny + 4.0 * inv
                    if proj > max_proj:
                        max_proj = proj
                lr = self._label_rotate_handle_pos()
                lr_proj = (
                    (lr.x() - mx) * nx + (lr.y() - my) * ny + _LABEL_ROTATE_HIT_RADIUS * inv
                )
                max_proj = max(max_proj, lr_proj)
                offset = max(offset, max_proj + (_ROTATE_HIT_RADIUS + 4.0) * inv)
            rot_pt = QPointF(mx + nx * offset, my + ny * offset)
            if self._has_label_rotate_handle():
                lr = self._label_rotate_handle_pos()
                if math.hypot(rot_pt.x() - lr.x(), rot_pt.y() - lr.y()) < min_sep:
                    lr_proj = (lr.x() - mx) * nx + (lr.y() - my) * ny
                    offset = max(offset, lr_proj + min_sep)
                    rot_pt = QPointF(mx + nx * offset, my + ny * offset)
            return rot_pt

        base_x = self._geom_rect.center().x()
        base_y = self._geom_rect.top()
        rot_y = base_y - _ROTATE_OFFSET * inv
        rot_pt = QPointF(base_x, rot_y)
        if self._has_label_rotate_handle():
            lr = self._label_rotate_handle_pos()
            if math.hypot(rot_pt.x() - lr.x(), rot_pt.y() - lr.y()) < min_sep:
                rot_pt = QPointF(base_x, min(rot_y, lr.y() - min_sep))
        return rot_pt

    def _hit_test_handle(self, pos: QPointF) -> tuple[str, int] | None:
        if not self.isSelected() or self._locked:
            return None
        inv = self._inv_zoom()
        rot_pt = self._rotate_handle_pos()
        if math.hypot(pos.x() - rot_pt.x(), pos.y() - rot_pt.y()) <= _ROTATE_HIT_RADIUS * inv:
            return ("rotate", -1)
        hit_half = _HANDLE_HIT_HALF * inv
        anchor_hit = (_HANDLE_HALF + 2.0) * inv
        best_vertex: int | None = None
        best_v_dist = float("inf")
        for idx, pt in enumerate(self._spec.points):
            if abs(pos.x() - pt.x) <= hit_half and abs(pos.y() - pt.y) <= hit_half:
                dist = math.hypot(pos.x() - pt.x, pos.y() - pt.y)
                if dist < best_v_dist:
                    best_v_dist = dist
                    best_vertex = idx
        if best_vertex is not None:
            return ("vertex", best_vertex)
        if self._supports_edge_stretch():
            best_edge: int | None = None
            best_e_dist = float("inf")
            for edge_idx, edge in enumerate(("n", "e", "s", "w")):
                ep = self._edge_handle_pos(edge)
                anchor = self._edge_handle_anchor(edge)
                in_ep = abs(pos.x() - ep.x()) <= hit_half and abs(pos.y() - ep.y()) <= hit_half
                in_anchor = (
                    abs(pos.x() - anchor.x()) <= anchor_hit
                    and abs(pos.y() - anchor.y()) <= anchor_hit
                )
                if in_ep or in_anchor:
                    dist = min(
                        math.hypot(pos.x() - ep.x(), pos.y() - ep.y()),
                        math.hypot(pos.x() - anchor.x(), pos.y() - anchor.y()),
                    )
                    if dist < best_e_dist:
                        best_e_dist = dist
                        best_edge = edge_idx
            if best_edge is not None:
                return ("edge", best_edge)
        if self._has_label_rotate_handle():
            lr = self._label_rotate_handle_pos()
            if math.hypot(pos.x() - lr.x(), pos.y() - lr.y()) <= _LABEL_ROTATE_HIT_RADIUS * inv:
                return ("label_rotate", -1)
        return None

    def _anchor_point(self) -> QPointF:
        pts = self._spec.points
        if self._spec.kind is MeasurementKind.DISTANCE:
            return QPointF(0.5 * (pts[0].x + pts[1].x), 0.5 * (pts[0].y + pts[1].y))
        if self._spec.kind is MeasurementKind.ANGLE:
            return QPointF(pts[1].x, pts[1].y)
        if self._spec.kind is MeasurementKind.POLYLINE:
            if len(pts) == 2:
                return QPointF(0.5 * (pts[0].x + pts[1].x), 0.5 * (pts[0].y + pts[1].y))
            mid = pts[len(pts) // 2]
            return QPointF(mid.x, mid.y)
        cx = sum(p.x for p in pts) / len(pts)
        cy = sum(p.y for p in pts) / len(pts)
        return QPointF(cx, cy)

    def _label_line_angle_deg(self) -> float:
        if self._spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE):
            return _primary_polyline_angle_deg(self._spec.points)
        return 0.0

    def _label_angle_deg(self) -> float:
        return effective_label_rotation_deg(
            self._spec.label_style,
            self._label_line_angle_deg(),
        )

    def _hit_test_label(self, pos: QPointF) -> bool:
        if not self._label_text or self._label_rect.isEmpty():
            return False
        return _point_in_rotated_rect(pos, self._label_rect, self._label_angle_deg())

    def _rebuild_geometry(self) -> None:
        self.prepareGeometryChange()
        spec = self._spec
        pts = spec.points
        inv = self._inv_zoom()
        style = spec.label_style

        path = QPainterPath(QPointF(pts[0].x, pts[0].y))
        for pt in pts[1:]:
            path.lineTo(pt.x, pt.y)
        if spec.kind is MeasurementKind.AREA:
            path.closeSubpath()
        self._geometry_path = path
        self._geom_rect = path.boundingRect()

        value = evaluate_measurement(spec)
        comment = spec.comment.strip() if spec.comment and spec.comment.strip() else ""
        if style.show_value:
            base_label = (
                spec.label_override if spec.label_override is not None else value.formatted
            )
            self._label_text = f"{base_label}\n{comment}" if comment else base_label
        else:
            self._label_text = comment

        self._font = _label_font_from_style(style)
        anchor = self._anchor_point()
        line_angle = self._label_line_angle_deg()
        eff_angle = self._label_angle_deg()
        if self._label_text:
            self._label_rect = _compute_styled_label_rect(
                self._label_text,
                anchor,
                style,
                angle_deg=line_angle,
            )
        else:
            self._label_rect = QRectF()

        bounds = QRectF(self._geom_rect)
        if not self._label_rect.isEmpty():
            extra_bottom = 8.0 if style.shape is LabelShape.BUBBLE else 0.0
            label_poly = _rotated_rect_polygon(
                self._label_rect, eff_angle, extra_bottom=extra_bottom
            )
            bounds = bounds.united(label_poly.boundingRect())
            lr = self._label_rotate_handle_pos()
            lr_pad = (_LABEL_ROTATE_HIT_RADIUS + 4.0) * inv
            bounds = bounds.united(
                QRectF(lr.x() - lr_pad, lr.y() - lr_pad, lr_pad * 2.0, lr_pad * 2.0)
            )
            if (
                style.show_leader
                and math.hypot(style.offset_x, style.offset_y) > _LEADER_THRESHOLD_PT
            ):
                bounds = bounds.united(
                    QRectF(anchor.x() - 4.0, anchor.y() - 4.0, 8.0, 8.0)
                )

        rot_pt = self._rotate_handle_pos()
        rot_pad = (_ROTATE_HIT_RADIUS + 6.0) * inv
        bounds = bounds.united(
            QRectF(rot_pt.x() - rot_pad, rot_pt.y() - rot_pad, rot_pad * 2.0, rot_pad * 2.0)
        )
        cap_pad = max(10.0, spec.line_width * 6.5)
        pad_side = max(cap_pad, (_HANDLE_OUTSET + _HANDLE_HIT_HALF + 6.0) * inv)
        pad_top = max(pad_side, (_ROTATE_OFFSET + _ROTATE_HIT_RADIUS + 8.0) * inv)
        self._bounds = bounds.adjusted(-pad_side, -pad_top, pad_side, pad_side)
        self.update()

    def update_spec(self, new_spec: MeasurementSpec) -> None:
        """Update geometry, color, line width, unit, calibration, and label from ``new_spec``."""
        self._spec = new_spec
        self._rebuild_geometry()

    def boundingRect(self) -> QRectF:  # noqa: N802
        """Return bounds covering the measurement geometry, vertex markers, handles, and label."""
        return self._bounds

    def shape(self) -> QPainterPath:  # noqa: N802
        """Return a widened stroke path plus label rect and active handles while selected."""
        inv = self._inv_zoom()
        stroke_w = max(16.0 * inv, self._spec.line_width + 12.0 * inv)
        stroker = QPainterPathStroker()
        stroker.setWidth(stroke_w)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        hit = stroker.createStroke(self._geometry_path)
        hit.setFillRule(Qt.FillRule.WindingFill)
        if hit.isEmpty() and self._spec.points:
            p0 = self._spec.points[0]
            hit = _unite_ellipse(hit, QPointF(p0.x, p0.y), stroke_w * 0.5, stroke_w * 0.5)
        if not self._label_rect.isEmpty():
            eff_angle = self._label_angle_deg()
            lbl_path = QPainterPath()
            lbl_path.addPolygon(_rotated_rect_polygon(self._label_rect, eff_angle))
            lbl_path.closeSubpath()
            hit = _unite_path(hit, lbl_path)
            style = self._spec.label_style
            if (
                style.show_leader
                and math.hypot(style.offset_x, style.offset_y) > _LEADER_THRESHOLD_PT
            ):
                anchor = self._anchor_point()
                exit_pt = _leader_box_exit_point(anchor, self._label_rect, eff_angle)
                if exit_pt is not None:
                    leader_p = QPainterPath(anchor)
                    leader_p.lineTo(exit_pt)
                    l_stroker = QPainterPathStroker()
                    l_stroker.setWidth(max(6.0 * inv, 4.0))
                    hit = _unite_path(hit, l_stroker.createStroke(leader_p))
        if self._spec.kind is MeasurementKind.AREA:
            area_path = QPainterPath(self._geometry_path)
            area_path.setFillRule(Qt.FillRule.WindingFill)
            hit = _unite_path(hit, area_path)
        if self.isSelected() and not self._locked:
            hit_half = _HANDLE_HIT_HALF * inv
            anchor_hit = (_HANDLE_HALF + 2.0) * inv
            for pt in self._spec.points:
                hit = _unite_rect(
                    hit,
                    QRectF(pt.x - hit_half, pt.y - hit_half, hit_half * 2.0, hit_half * 2.0),
                )
            if self._supports_edge_stretch():
                for edge in ("n", "e", "s", "w"):
                    ep = self._edge_handle_pos(edge)
                    anchor = self._edge_handle_anchor(edge)
                    hit = _unite_rect(
                        hit,
                        QRectF(
                            ep.x() - hit_half,
                            ep.y() - hit_half,
                            hit_half * 2.0,
                            hit_half * 2.0,
                        ),
                    )
                    hit = _unite_rect(
                        hit,
                        QRectF(
                            anchor.x() - anchor_hit,
                            anchor.y() - anchor_hit,
                            anchor_hit * 2.0,
                            anchor_hit * 2.0,
                        ),
                    )
            rot_pt = self._rotate_handle_pos()
            rot_hit = _ROTATE_HIT_RADIUS * inv
            hit = _unite_ellipse(hit, rot_pt, rot_hit, rot_hit)
            if self._has_label_rotate_handle():
                lr = self._label_rotate_handle_pos()
                lr_hit = _LABEL_ROTATE_HIT_RADIUS * inv
                hit = _unite_ellipse(hit, lr, lr_hit, lr_hit)
        return hit

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        """Paint geometry, end caps, styled label callout, and selection transform handles."""
        _ = (option, widget)
        spec = self._spec
        r, g, b = (round(c * 255) for c in spec.color)
        alpha = max(12, min(255, round(spec.opacity * 255)))
        stroke_color = QColor(r, g, b, alpha)
        selected = self.isSelected()
        inv = self._inv_zoom()

        if selected:
            glow_pen = QPen(QColor(25, 118, 210, 140), spec.line_width + 4.0)
            glow_pen.setCosmetic(True)
            glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            glow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(glow_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self._geometry_path)

        pen_style = Qt.PenStyle.SolidLine
        if spec.line_style is LineStyle.DASHED:
            pen_style = Qt.PenStyle.DashLine
        elif spec.line_style is LineStyle.DOTTED:
            pen_style = Qt.PenStyle.DotLine
        pen = QPen(stroke_color, spec.line_width + (0.8 if selected else 0.0), pen_style)
        pen.setCosmetic(True)
        painter.setPen(pen)

        if spec.kind is MeasurementKind.AREA:
            poly = QPolygonF([QPointF(p.x, p.y) for p in spec.points])
            fill_alpha = round((72 if selected else 56) * spec.opacity)
            painter.setBrush(QBrush(QColor(r, g, b, fill_alpha)))
            painter.drawPolygon(poly)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if spec.line_style is LineStyle.WAVY:
                painter.drawPath(_build_wavy_path(spec.points, spec.line_width))
            elif spec.line_style is LineStyle.DOUBLE:
                p_left, p_right = _build_double_paths(spec.points, spec.line_width)
                painter.drawPath(p_left)
                painter.drawPath(p_right)
            else:
                painter.drawPath(self._geometry_path)
            if spec.kind is MeasurementKind.ANGLE and len(spec.points) == 3:
                pa, pv, pb = spec.points
                la = math.hypot(pa.x - pv.x, pa.y - pv.y)
                lb = math.hypot(pb.x - pv.x, pb.y - pv.y)
                arc_r = min(26.0, 0.4 * min(la, lb))
                if arc_r > 2.0:
                    a1 = math.degrees(math.atan2(-(pa.y - pv.y), pa.x - pv.x))
                    a2 = math.degrees(math.atan2(-(pb.y - pv.y), pb.x - pv.x))
                    span = (a2 - a1) % 360.0
                    if span > 180.0:
                        span -= 360.0
                    arc_rect = QRectF(pv.x - arc_r, pv.y - arc_r, arc_r * 2.0, arc_r * 2.0)
                    painter.drawArc(arc_rect, round(a1 * 16.0), round(span * 16.0))

        # End caps for DISTANCE and POLYLINE measurements.
        if (
            spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE)
            and len(spec.points) >= 2
            and spec.end_cap is not LineEndStyle.NONE
        ):
            start_ref, end_ref = _polyline_end_neighbors(spec.points)
            if start_ref is not None:
                _draw_line_cap(
                    painter,
                    QPointF(spec.points[0].x, spec.points[0].y),
                    QPointF(start_ref.x, start_ref.y),
                    spec.end_cap,
                    stroke_color,
                    spec.line_width,
                )
            if end_ref is not None:
                _draw_line_cap(
                    painter,
                    QPointF(spec.points[-1].x, spec.points[-1].y),
                    QPointF(end_ref.x, end_ref.y),
                    spec.end_cap,
                    stroke_color,
                    spec.line_width,
                )

        if not selected:
            marker_pts: Sequence[Point2D]
            if spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE):
                marker_pts = spec.points[1:-1] if len(spec.points) > 2 else ()
            else:
                marker_pts = spec.points
            if marker_pts:
                marker_pen = QPen(QColor(255, 255, 255), 1.0)
                marker_pen.setCosmetic(True)
                painter.setPen(marker_pen)
                painter.setBrush(QBrush(stroke_color))
                radius = 3.0 * inv
                for pt in marker_pts:
                    painter.drawEllipse(QPointF(pt.x, pt.y), radius, radius)

        # Styled label callout (painted below handles when selected so handles stay unobstructed).
        if self._label_text and not self._label_rect.isEmpty():
            _draw_styled_label(
                painter,
                self._label_rect,
                self._label_text,
                spec.label_style,
                spec.color,
                selected=selected,
                angle_deg=self._label_line_angle_deg(),
                anchor_pt=self._anchor_point(),
                show_leader=spec.label_style.show_leader,
            )

        if selected:
            handle_color = QColor(120, 120, 120) if self._locked else QColor(25, 118, 210)
            box_pen = QPen(handle_color, 1.2, Qt.PenStyle.DashLine)
            box_pen.setCosmetic(True)
            painter.setPen(box_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            if spec.kind is MeasurementKind.DISTANCE and len(spec.points) == 2:
                half_w = max(4.0, spec.line_width * 0.5 + 3.0) * inv
                corners = oriented_segment_outline(spec.points[0], spec.points[1], half_w)
                painter.drawPolygon(QPolygonF([QPointF(c.x, c.y) for c in corners]))
                top_mid = QPointF(
                    (spec.points[0].x + spec.points[1].x) * 0.5,
                    (spec.points[0].y + spec.points[1].y) * 0.5,
                )
            elif spec.kind is MeasurementKind.POLYLINE:
                painter.drawPath(self._geometry_path)
                top_mid = QPointF(self._geom_rect.center().x(), self._geom_rect.top())
            else:
                painter.drawRect(self._geom_rect)
                if self._supports_edge_stretch():
                    top_mid = QPointF(
                        self._geom_rect.center().x(),
                        self._geom_rect.top() - (_HANDLE_OUTSET + _HANDLE_HALF) * inv,
                    )
                else:
                    top_mid = QPointF(self._geom_rect.center().x(), self._geom_rect.top())

            if not self._locked:
                rot_pt = self._rotate_handle_pos()
                _draw_rotate_handle(
                    painter,
                    top_mid,
                    rot_pt,
                    _ROTATE_RADIUS * inv,
                    inv,
                    accent=handle_color,
                    hover_fill=QColor(30, 82, 142),
                    is_hovered=self._hovered_handle == ("rotate", -1),
                )

                h_half = _HANDLE_HALF * inv
                for idx, pt in enumerate(spec.points):
                    _draw_vertex_handle(
                        painter,
                        QPointF(pt.x, pt.y),
                        h_half,
                        inv,
                        accent=handle_color,
                        is_hovered=self._hovered_handle == ("vertex", idx),
                    )

                if self._supports_edge_stretch():
                    for edge_idx, edge in enumerate(("n", "e", "s", "w")):
                        _draw_diamond_handle(
                            painter,
                            self._edge_handle_pos(edge),
                            h_half,
                            accent=handle_color,
                            is_hovered=self._hovered_handle == ("edge", edge_idx),
                        )

                if self._has_label_rotate_handle():
                    _draw_rotate_handle(
                        painter,
                        self._label_rotate_stem_base(),
                        self._label_rotate_handle_pos(),
                        _LABEL_ROTATE_RADIUS * inv,
                        inv,
                        accent=QColor(0, 145, 136),
                        hover_fill=QColor(0, 115, 108),
                        is_hovered=self._hovered_handle == ("label_rotate", -1),
                        draw_arc_hint=True,
                    )

    def hoverMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Update cursor shape and hover highlight for vertex/edge/rotate handles and label."""
        hit = self._hit_test_handle(event.pos())
        if hit is not None:
            kind, idx = hit
            if kind == "edge":
                edge_name = ("n", "e", "s", "w")[idx]
                self.setCursor(
                    Qt.CursorShape.SizeVerCursor
                    if edge_name in ("n", "s")
                    else Qt.CursorShape.SizeHorCursor
                )
            else:
                self.setCursor(Qt.CursorShape.CrossCursor)
        elif self.isSelected() and not self._locked and self._hit_test_label(event.pos()):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.isSelected() and not self._locked:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        if hit != self._hovered_handle:
            self._hovered_handle = hit
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._hovered_handle is not None:
            self._hovered_handle = None
            self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Begin vertex drag, label drag, rotation, or body translation."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        was_selected = self.isSelected()
        if not was_selected:
            mods = event.modifiers()
            multi_mod = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            if not (mods & multi_mod):
                scene = self.scene()
                if scene is not None:
                    scene.clearSelection()
            self.setSelected(True)

        if self._locked:
            self._active_vertex = None
            self._active_edge = None
            self._active_handle = None
            self._rotating = False
            self._rotating_label = False
            self._dragging_body = False
            self._dragging_label = False
            event.accept()
            return

        hit = self._hit_test_handle(event.pos())
        self._drag_start_scene = event.scenePos()
        self._initial_points = self._spec.points
        self._initial_rect_tuple = (
            float(self._geom_rect.x()),
            float(self._geom_rect.y()),
            float(self._geom_rect.width()),
            float(self._geom_rect.height()),
        )
        self._initial_center = self._geom_rect.center()
        self._initial_rot_angle = math.degrees(
            math.atan2(
                event.scenePos().y() - self._initial_center.y(),
                event.scenePos().x() - self._initial_center.x(),
            )
        )
        self._initial_label_offset = (
            float(self._spec.label_style.offset_x),
            float(self._spec.label_style.offset_y),
        )
        self._initial_label_rotation = float(self._spec.label_style.rotation)
        self._initial_label_center = QPointF(self._label_rect.center())
        self._initial_label_pointer_angle = math.degrees(
            math.atan2(
                event.scenePos().y() - self._initial_label_center.y(),
                event.scenePos().x() - self._initial_label_center.x(),
            )
        )
        self._initial_label_align_angle = (
            _normalize_upright_angle(self._label_line_angle_deg())
            if self._spec.label_style.align_with_line
            else 0.0
        )
        self._initial_spec = self._spec
        self._spec_dirty_during_drag = False
        self._active_handle = None
        self._dragging_label = False
        self._rotating_label = False

        if hit is not None:
            kind, idx = hit
            if kind == "rotate":
                self._rotating = True
                self._active_vertex = None
                self._active_edge = None
                self._dragging_body = False
            elif kind == "label_rotate":
                self._rotating_label = True
                self._active_handle = "label_rotate"
                self._rotating = False
                self._active_vertex = None
                self._active_edge = None
                self._dragging_body = False
            elif kind == "edge":
                self._active_edge = ("n", "e", "s", "w")[idx]
                self._active_vertex = None
                self._rotating = False
                self._dragging_body = False
            else:
                self._active_vertex = idx
                self._active_edge = None
                self._rotating = False
                self._dragging_body = False
            event.accept()
            return

        if was_selected and self._hit_test_label(event.pos()):
            self._active_vertex = None
            self._active_edge = None
            self._rotating = False
            self._rotating_label = False
            self._dragging_body = False
            self._dragging_label = True
            self._active_handle = "label"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        self._active_vertex = None
        self._active_edge = None
        self._rotating = False
        self._rotating_label = False
        self._dragging_body = True
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Apply live label drag/rotate, vertex resize, edge stretch, rotation, or body move."""
        if (
            self._active_vertex is None
            and self._active_edge is None
            and not self._rotating
            and not self._rotating_label
            and not self._dragging_body
            and not self._dragging_label
        ):
            super().mouseMoveEvent(event)
            return

        scene_pos = event.scenePos()
        mods = event.modifiers()
        shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl_held = bool(mods & Qt.KeyboardModifier.ControlModifier)

        if self._rotating_label:
            cx = float(self._initial_label_center.x())
            cy = float(self._initial_label_center.y())
            cur_angle = math.degrees(math.atan2(scene_pos.y() - cy, scene_pos.x() - cx))
            raw_delta = cur_angle - self._initial_label_pointer_angle
            init_effective = self._initial_label_align_angle + self._initial_label_rotation
            final_global, applied_delta = compute_rotation_angles(
                init_effective,
                raw_delta,
                shift_held=shift_held,
                ctrl_held=ctrl_held,
                step_deg=10.0,
            )
            if ctrl_held:
                new_rot = _clamp_label_rotation(final_global - self._initial_label_align_angle)
            else:
                new_rot = _clamp_label_rotation(self._initial_label_rotation + applied_delta)
            new_style = replace(self._initial_spec.label_style, rotation=new_rot)
            self._spec = replace(self._initial_spec, label_style=new_style)
            self._rebuild_geometry()
            self._spec_dirty_during_drag = True
            self.spec_preview.emit(self._uid, self._spec)
            if self._callbacks.show_hud is not None:
                if ctrl_held:
                    hud = f"{final_global:.1f}° (global)"
                elif shift_held:
                    hud = f"{final_global:.1f}° (Δ {applied_delta:+.0f}°)"
                else:
                    hud = f"{final_global:.1f}°"
                self._callbacks.show_hud(scene_pos, hud)
            event.accept()
            return

        if self._dragging_label:
            dx = float(scene_pos.x() - self._drag_start_scene.x())
            dy = float(scene_pos.y() - self._drag_start_scene.y())
            new_ox = self._initial_label_offset[0] + dx
            new_oy = self._initial_label_offset[1] + dy
            if ctrl_held:
                new_ox = round(new_ox / 5.0) * 5.0
                new_oy = round(new_oy / 5.0) * 5.0
            new_style = replace(
                self._initial_spec.label_style,
                offset_x=new_ox,
                offset_y=new_oy,
            )
            self._spec = replace(self._initial_spec, label_style=new_style)
            self._rebuild_geometry()
            self._spec_dirty_during_drag = True
            self.spec_preview.emit(self._uid, self._spec)
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(scene_pos, f"ΔX {new_ox:+.0f}, ΔY {new_oy:+.0f} pt")
            event.accept()
            return

        if self._active_vertex is not None:
            pts = list(self._initial_points)
            target = Point2D(float(scene_pos.x()), float(scene_pos.y()))
            if ctrl_held and len(pts) >= 2:
                anchor_idx = self._active_vertex - 1 if self._active_vertex > 0 else 1
                target = snap_point_to_angle_step(
                    pts[anchor_idx], target, ctrl_held=True, step_deg=10.0
                )
            elif shift_held and self._callbacks.get_other_rects is not None:
                others = self._callbacks.get_other_rects("measurement", self._uid, self._group_id)
                target, guides = snap_point_to_rects(
                    target, others, threshold=10.0 * self._inv_zoom()
                )
                if guides and self._callbacks.show_guides is not None:
                    self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                else:
                    self._clear_feedback()
            else:
                self._clear_feedback()
            pts[self._active_vertex] = target
            self._spec = replace(self._spec, points=tuple(pts))
            self._rebuild_geometry()
            self._spec_dirty_during_drag = True
            self.spec_preview.emit(self._uid, self._spec)
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(scene_pos, evaluate_measurement(self._spec).formatted)
            event.accept()
            return

        if self._active_edge is not None:
            ox, oy, ow, oh = self._initial_rect_tuple
            dx = float(scene_pos.x() - self._drag_start_scene.x())
            dy = float(scene_pos.y() - self._drag_start_scene.y())
            nx, ny, nw, nh = ox, oy, ow, oh
            if self._active_edge == "n":
                ny = oy + dy
                nh = max(4.0, oh - dy)
                if nh == 4.0:
                    ny = oy + oh - 4.0
            elif self._active_edge == "s":
                nh = max(4.0, oh + dy)
            elif self._active_edge == "w":
                nx = ox + dx
                nw = max(4.0, ow - dx)
                if nw == 4.0:
                    nx = ox + ow - 4.0
            elif self._active_edge == "e":
                nw = max(4.0, ow + dx)
            role = _RESIZE_ROLE_MAP[self._active_edge]
            if shift_held and self._callbacks.get_other_rects is not None:
                others = self._callbacks.get_other_rects("measurement", self._uid, self._group_id)
                sdx, sdy, guides = snap_resize_edges(
                    QRectF(nx, ny, nw, nh), role, others, threshold=10.0 * self._inv_zoom()
                )
                if guides:
                    if self._active_edge == "n":
                        ny += sdy
                        nh = max(4.0, nh - sdy)
                    elif self._active_edge == "s":
                        nh = max(4.0, nh + sdy)
                    elif self._active_edge == "w":
                        nx += sdx
                        nw = max(4.0, nw - sdx)
                    elif self._active_edge == "e":
                        nw = max(4.0, nw + sdx)
                    if self._callbacks.show_guides is not None:
                        self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                else:
                    self._clear_feedback()
            elif ctrl_held:
                nx, ny, nw, nh = _snap_resize_rect_to_step(
                    nx, ny, nw, nh, role, step=DEFAULT_GRID_STEP_PT, min_w=4.0, min_h=4.0
                )
            else:
                self._clear_feedback()
            scaled = scale_points_in_rect(
                self._initial_points, (ox, oy, ow, oh), (nx, ny, nw, nh)
            )
            self._spec = replace(self._spec, points=scaled)
            self._rebuild_geometry()
            self._spec_dirty_during_drag = True
            self.spec_preview.emit(self._uid, self._spec)
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(scene_pos, evaluate_measurement(self._spec).formatted)
            event.accept()
            return

        if self._rotating:
            cx = float(self._initial_center.x())
            cy = float(self._initial_center.y())
            cur_angle = math.degrees(math.atan2(scene_pos.y() - cy, scene_pos.x() - cx))
            initial_global = _measurement_base_angle_deg(self._initial_points)
            raw_delta = cur_angle - self._initial_rot_angle
            final_global, delta_angle = compute_rotation_angles(
                initial_global,
                raw_delta,
                shift_held=shift_held,
                ctrl_held=ctrl_held,
                step_deg=10.0,
            )
            rotated = rotate_points_around_center(self._initial_points, cx, cy, delta_angle)
            self._spec = replace(self._spec, points=rotated)
            self._rebuild_geometry()
            if self._callbacks.show_hud is not None:
                if ctrl_held:
                    hud = f"{final_global:.1f}° (global)"
                elif shift_held:
                    hud = f"{final_global:.1f}° (Δ {delta_angle:+.0f}°)"
                else:
                    hud = f"{final_global:.1f}°"
                self._callbacks.show_hud(scene_pos, hud)
            self._spec_dirty_during_drag = True
            event.accept()
            return

        delta = scene_pos - self._drag_start_scene
        dx, dy = float(delta.x()), float(delta.y())
        if ctrl_held:
            mode = (
                self._callbacks.get_grid_mode()
                if self._callbacks.get_grid_mode is not None
                else GridSnapMode.OBJECT
            )
            base_angle = _measurement_base_angle_deg(self._initial_points)
            dx, dy = snap_translation_to_grid(
                (float(self._initial_points[0].x), float(self._initial_points[0].y)),
                dx,
                dy,
                angle_deg=base_angle,
                mode=mode,
                step=DEFAULT_GRID_STEP_PT,
            )
            if self._callbacks.show_guides is not None:
                guide_angle = base_angle if mode is GridSnapMode.OBJECT else 0.0
                center = QPointF(self._initial_center.x() + dx, self._initial_center.y() + dy)
                self._callbacks.show_guides(
                    _build_grid_guides(center, guide_angle),
                    QColor(25, 118, 210, 130),
                )
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(scene_pos, f"Δ {dx:+.0f}, {dy:+.0f} pt")
        elif shift_held and self._callbacks.get_other_rects is not None:
            ox, oy, ow, oh = self._initial_rect_tuple
            cand_rect = QRectF(ox + dx, oy + dy, ow, oh)
            others = self._callbacks.get_other_rects("measurement", self._uid, self._group_id)
            sdx, sdy, guides = snap_rect_to_edges(
                cand_rect, others, threshold=10.0 * self._inv_zoom()
            )
            dx += sdx
            dy += sdy
            if guides:
                if self._callbacks.show_guides is not None:
                    self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                if self._callbacks.show_hud is not None:
                    self._callbacks.show_hud(scene_pos, "Snap")
            else:
                self._clear_feedback()
        else:
            self._clear_feedback()

        moved = translate_points(self._initial_points, dx, dy)
        self._spec = replace(self._spec, points=moved)
        self._rebuild_geometry()
        if self._group_id is not None and self._callbacks.preview_group_delta is not None:
            self._callbacks.preview_group_delta(self._group_id, "measurement", self._uid, dx, dy)
        self._spec_dirty_during_drag = True
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Finalize drag interaction and emit ``spec_changed`` if modified."""
        was_body = self._dragging_body
        was_label = self._dragging_label
        was_active = (
            self._active_vertex is not None
            or self._active_edge is not None
            or self._active_handle is not None
            or self._rotating
            or self._rotating_label
            or self._dragging_body
            or self._dragging_label
        )
        self._active_vertex = None
        self._active_edge = None
        self._active_handle = None
        self._rotating = False
        self._rotating_label = False
        self._dragging_body = False
        self._dragging_label = False
        self._clear_feedback()
        if was_label:
            if self.isSelected() and not self._locked and self._hit_test_label(event.pos()):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            elif self.isSelected() and not self._locked:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.unsetCursor()
        if was_body and self._group_id is not None and self._callbacks.clear_group_delta:
            self._callbacks.clear_group_delta(self._group_id)
        if was_active:
            if self._spec_dirty_during_drag:
                self._spec_dirty_during_drag = False
                self.spec_changed.emit(self._uid, self._spec)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        """Emit ``edit_requested`` so the viewer can open the measurement editor dialog."""
        self.edit_requested.emit("measurement", self._uid)
        event.accept()


def _build_wavy_path(points: tuple[Point2D, ...], line_width: float) -> QPainterPath:
    path = QPainterPath()
    if len(points) < 2:
        return path
    amp = max(2.0, line_width * 1.4)
    wavelength = 10.0
    path.moveTo(points[0].x, points[0].y)
    for i in range(len(points) - 1):
        p0, p1 = points[i], points[i + 1]
        dx = p1.x - p0.x
        dy = p1.y - p0.y
        seg_len = math.hypot(dx, dy)
        if seg_len < 1e-3:
            continue
        nx, ny = -dy / seg_len, dx / seg_len
        steps = max(4, int(seg_len / 2.5))
        for s in range(1, steps + 1):
            t = s / steps
            wave = math.sin(t * seg_len * 2.0 * math.pi / wavelength) * amp
            path.lineTo(p0.x + dx * t + nx * wave, p0.y + dy * t + ny * wave)
    return path


def _build_double_paths(
    points: tuple[Point2D, ...], line_width: float
) -> tuple[QPainterPath, QPainterPath]:
    offset = max(1.6, line_width * 0.9)
    left = QPainterPath()
    right = QPainterPath()
    if len(points) < 2:
        return (left, right)
    for i in range(len(points) - 1):
        p0, p1 = points[i], points[i + 1]
        dx, dy = p1.x - p0.x, p1.y - p0.y
        seg_len = math.hypot(dx, dy)
        if seg_len < 1e-3:
            continue
        nx, ny = -dy / seg_len * offset, dx / seg_len * offset
        if i == 0:
            left.moveTo(p0.x + nx, p0.y + ny)
            right.moveTo(p0.x - nx, p0.y - ny)
        else:
            left.lineTo(p0.x + nx, p0.y + ny)
            right.lineTo(p0.x - nx, p0.y - ny)
        left.lineTo(p1.x + nx, p1.y + ny)
        right.lineTo(p1.x - nx, p1.y - ny)
    return (left, right)


_LEADER_THRESHOLD_PT = 18.0


def _to_qcolor(
    color: QColor | tuple[float, float, float],
    *,
    alpha: int | None = None,
) -> QColor:
    """Convert an RGB float 3-tuple or ``QColor`` into a ``QColor``."""
    if isinstance(color, QColor):
        out = QColor(color)
        if alpha is not None:
            out.setAlpha(max(0, min(255, alpha)))
        return out
    r, g, b = (max(0, min(255, round(c * 255))) for c in color)
    return QColor(r, g, b, 255 if alpha is None else max(0, min(255, alpha)))


def _normalize_upright_angle(angle_deg: float) -> float:
    """Fold ``angle_deg`` into ``(-90.0, 90.0]`` so aligned label text remains upright."""
    ang = ((angle_deg + 180.0) % 360.0) - 180.0
    if ang > 90.0:
        ang -= 180.0
    elif ang <= -90.0:
        ang += 180.0
    return ang


def _primary_polyline_angle_deg(points: Sequence[Point2D]) -> float:
    """Return an upright segment angle in degrees for a line or polyline."""
    n = len(points)
    if n < 2:
        return 0.0
    if n == 2:
        dx = points[1].x - points[0].x
        dy = points[1].y - points[0].y
        if math.hypot(dx, dy) > 1e-6:
            return _normalize_upright_angle(math.degrees(math.atan2(dy, dx)))
        return 0.0
    mid = n // 2
    candidates = [(mid - 1, mid), (mid, min(n - 1, mid + 1))]
    candidates.extend((i, i + 1) for i in range(n - 1))
    for i0, i1 in candidates:
        if 0 <= i0 < n and 0 <= i1 < n and i0 != i1:
            dx = points[i1].x - points[i0].x
            dy = points[i1].y - points[i0].y
            if math.hypot(dx, dy) > 1e-6:
                return _normalize_upright_angle(math.degrees(math.atan2(dy, dx)))
    return 0.0


def _polyline_end_neighbors(points: Sequence[Point2D]) -> tuple[Point2D | None, Point2D | None]:
    """Return ``(first_distinct_after_start, last_distinct_before_end)`` for cap orientation."""
    if len(points) < 2:
        return (None, None)
    start_ref: Point2D | None = None
    for pt in points[1:]:
        if math.hypot(pt.x - points[0].x, pt.y - points[0].y) > 1e-6:
            start_ref = pt
            break
    end_ref: Point2D | None = None
    for pt in reversed(points[:-1]):
        if math.hypot(points[-1].x - pt.x, points[-1].y - pt.y) > 1e-6:
            end_ref = pt
            break
    return (start_ref, end_ref)


def _label_font_from_style(style: LabelStyle) -> QFont:
    """Create a ``QFont`` matching ``style`` font size, weight, and italic settings."""
    font = QFont()
    font.setPointSizeF(max(5.0, float(style.font_size)))
    font.setBold(bool(style.bold))
    font.setItalic(bool(style.italic))
    return font


def _compute_styled_label_rect(
    text: str,
    anchor: QPointF,
    style: LabelStyle,
    *,
    angle_deg: float = 0.0,
) -> QRectF:
    """Compute the unrotated label box centered at the offset anchor for ``text`` and ``style``."""
    if not text:
        return QRectF()
    font = _label_font_from_style(style)
    fm = QFontMetricsF(font)
    lines = text.splitlines() or [text]
    tw = max((fm.horizontalAdvance(line) for line in lines), default=0.0)
    th = fm.lineSpacing() * len(lines)
    pad_y = max(3.0, style.font_size * 0.32)
    box_h = th + 2.0 * pad_y
    extra_x = (
        min(box_h * 0.35, 9.0)
        if style.shape in (LabelShape.PILL, LabelShape.HEXAGON)
        else 0.0
    )
    if style.border_style is LabelBorderStyle.DOUBLE:
        extra_x += 2.0
    pad_x = max(6.0, style.font_size * 0.55) + extra_x
    box_w = max(24.0, tw + 2.0 * pad_x)

    eff_angle = _normalize_upright_angle(angle_deg) if style.align_with_line else 0.0
    if style.align_with_line and abs(eff_angle) > 1e-3:
        rad = math.radians(eff_angle)
        gap = box_h * 0.5 + 6.0
        base_cx = anchor.x() + math.sin(rad) * gap
        base_cy = anchor.y() - math.cos(rad) * gap
    else:
        base_cx = anchor.x()
        base_cy = anchor.y() - box_h * 0.5 - 6.0

    cx = base_cx + style.offset_x
    cy = base_cy + style.offset_y
    return QRectF(cx - box_w * 0.5, cy - box_h * 0.5, box_w, box_h)


def _rotated_rect_polygon(
    rect: QRectF,
    angle_deg: float,
    *,
    extra_bottom: float = 0.0,
) -> QPolygonF:
    """Return the 4 rotated corners of ``rect`` around ``rect.center()``."""
    if rect.isEmpty():
        return QPolygonF()
    c = rect.center()
    hw = rect.width() * 0.5
    hh = rect.height() * 0.5
    local_corners = (
        (-hw, -hh),
        (hw, -hh),
        (hw, hh + extra_bottom),
        (-hw, hh + extra_bottom),
    )
    if abs(angle_deg) <= 1e-4:
        return QPolygonF([QPointF(c.x() + lx, c.y() + ly) for lx, ly in local_corners])
    pts: list[QPointF] = []
    for lx, ly in local_corners:
        rx, ry = _rotate_vec(lx, ly, angle_deg)
        pts.append(QPointF(c.x() + rx, c.y() + ry))
    return QPolygonF(pts)


def _point_in_rotated_rect(pt: QPointF, rect: QRectF, angle_deg: float) -> bool:
    """Return True if ``pt`` lies inside ``rect`` rotated by ``angle_deg`` around its center."""
    if rect.isEmpty():
        return False
    c = rect.center()
    lx, ly = _rotate_vec(pt.x() - c.x(), pt.y() - c.y(), -angle_deg)
    return abs(lx) <= rect.width() * 0.5 and abs(ly) <= rect.height() * 0.5


def _point_to_rotated_rect_distance(pt: QPointF, rect: QRectF, angle_deg: float) -> float:
    """Return Euclidean distance from ``pt`` to the nearest point of the rotated ``rect``."""
    if rect.isEmpty():
        return 0.0
    c = rect.center()
    lx, ly = _rotate_vec(pt.x() - c.x(), pt.y() - c.y(), -angle_deg)
    dx = max(0.0, abs(lx) - rect.width() * 0.5)
    dy = max(0.0, abs(ly) - rect.height() * 0.5)
    return math.hypot(dx, dy)


def _leader_box_exit_point(
    anchor_pt: QPointF,
    rect: QRectF,
    angle_deg: float,
) -> QPointF | None:
    """Compute where the segment from ``rect.center()`` to ``anchor_pt`` exits the rotated box."""
    if rect.isEmpty():
        return None
    c = rect.center()
    dx = anchor_pt.x() - c.x()
    dy = anchor_pt.y() - c.y()
    if math.hypot(dx, dy) <= 1e-6:
        return None
    lx, ly = _rotate_vec(dx, dy, -angle_deg)
    hw = rect.width() * 0.5
    hh = rect.height() * 0.5
    tx = (hw / abs(lx)) if abs(lx) > 1e-9 else float("inf")
    ty = (hh / abs(ly)) if abs(ly) > 1e-9 else float("inf")
    t_exit = min(tx, ty)
    if t_exit >= 1.0:
        return None
    ex_l = lx * t_exit
    ey_l = ly * t_exit
    ex, ey = _rotate_vec(ex_l, ey_l, angle_deg)
    return QPointF(c.x() + ex, c.y() + ey)


def _build_label_shape_path(
    rect: QRectF,
    shape: LabelShape,
    *,
    tail_target: QPointF | None = None,
) -> QPainterPath:
    """Build a crisp vector ``QPainterPath`` supporting all 7 ``LabelShape`` variants."""
    path = QPainterPath()
    if shape is LabelShape.NONE or rect.width() <= 0.0 or rect.height() <= 0.0:
        return path

    x0, y0 = float(rect.left()), float(rect.top())
    x1, y1 = float(rect.right()), float(rect.bottom())
    w, h = float(rect.width()), float(rect.height())

    if shape is LabelShape.RECT:
        path.addRect(rect)
        return path

    if shape is LabelShape.ROUNDED:
        r = min(5.0, w * 0.25, h * 0.35)
        path.addRoundedRect(rect, r, r)
        return path

    if shape is LabelShape.PILL:
        r = min(w * 0.5, h * 0.5)
        path.addRoundedRect(rect, r, r)
        return path

    if shape is LabelShape.HEXAGON:
        cut = min(h * 0.45, w * 0.22)
        cy = 0.5 * (y0 + y1)
        poly = QPolygonF(
            [
                QPointF(x0 + cut, y0),
                QPointF(x1 - cut, y0),
                QPointF(x1, cy),
                QPointF(x1 - cut, y1),
                QPointF(x0 + cut, y1),
                QPointF(x0, cy),
            ]
        )
        path.addPolygon(poly)
        path.closeSubpath()
        return path

    if shape is LabelShape.UNDERLINE_ONLY:
        path.moveTo(x0, y1)
        path.lineTo(x1, y1)
        return path

    # LabelShape.BUBBLE: rounded speech bubble with small bottom tail pointing toward anchor.
    r = min(5.0, w * 0.22, h * 0.35)
    d = r * 2.0
    avail_bottom = max(0.0, w - d)
    tail_hw = min(5.0, max(1.5, avail_bottom * 0.3))
    tail_h = min(6.5, max(3.5, h * 0.35))
    cx = 0.5 * (x0 + x1)
    if tail_target is not None and avail_bottom > tail_hw * 2.0:
        min_tx = x0 + r + tail_hw
        max_tx = x1 - r - tail_hw
        tx = min(max(float(tail_target.x()), min_tx), max_tx)
        aim_dx = max(-tail_hw * 1.1, min(tail_hw * 1.1, float(tail_target.x()) - tx))
        tip_x = tx + aim_dx
    else:
        tx = cx
        tip_x = cx

    path.moveTo(x0 + r, y0)
    path.lineTo(x1 - r, y0)
    if r > 0.1:
        path.arcTo(QRectF(x1 - d, y0, d, d), 90.0, -90.0)
    path.lineTo(x1, y1 - r)
    if r > 0.1:
        path.arcTo(QRectF(x1 - d, y1 - d, d, d), 0.0, -90.0)
    if avail_bottom >= tail_hw * 2.0:
        path.lineTo(tx + tail_hw, y1)
        path.lineTo(tip_x, y1 + tail_h)
        path.lineTo(tx - tail_hw, y1)
    path.lineTo(x0 + r, y1)
    if r > 0.1:
        path.arcTo(QRectF(x0, y1 - d, d, d), 270.0, -90.0)
    path.lineTo(x0, y0 + r)
    if r > 0.1:
        path.arcTo(QRectF(x0, y0, d, d), 180.0, -90.0)
    path.closeSubpath()
    return path


def _border_pen(
    border_style: LabelBorderStyle,
    border_color: QColor,
    border_width: float,
) -> QPen:
    """Create a cosmetic ``QPen`` matching ``border_style`` and ``border_width``."""
    pen_style = Qt.PenStyle.SolidLine
    if border_style is LabelBorderStyle.DASHED:
        pen_style = Qt.PenStyle.DashLine
    elif border_style is LabelBorderStyle.DOTTED:
        pen_style = Qt.PenStyle.DotLine
    pen = QPen(border_color, max(0.5, border_width), pen_style)
    pen.setCosmetic(True)
    if border_style is LabelBorderStyle.DOTTED:
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _paint_styled_container(
    painter: QPainter,
    rect: QRectF,
    *,
    shape: LabelShape,
    border_style: LabelBorderStyle,
    border_width: float,
    border_color: QColor,
    fill_color: QColor | None,
    tail_target: QPointF | None = None,
) -> None:
    """Paint background fill and styled border for any ``LabelShape`` and ``LabelBorderStyle``."""
    if shape is LabelShape.NONE or rect.width() <= 0.0 or rect.height() <= 0.0:
        return

    has_fill = fill_color is not None and fill_color.alpha() > 0
    has_border = border_style is not LabelBorderStyle.NONE

    if shape is LabelShape.UNDERLINE_ONLY:
        if has_fill and fill_color is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(fill_color))
            painter.drawRect(rect)
        if has_border:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            y_line = rect.bottom()
            if border_style is LabelBorderStyle.DOUBLE:
                gap = max(2.0, border_width * 1.6)
                pen = _border_pen(
                    LabelBorderStyle.SOLID, border_color, max(0.6, border_width * 0.65)
                )
                painter.setPen(pen)
                painter.drawLine(
                    QPointF(rect.left(), y_line - gap * 0.5),
                    QPointF(rect.right(), y_line - gap * 0.5),
                )
                painter.drawLine(
                    QPointF(rect.left(), y_line + gap * 0.5),
                    QPointF(rect.right(), y_line + gap * 0.5),
                )
            else:
                painter.setPen(_border_pen(border_style, border_color, border_width))
                painter.drawPath(_build_label_shape_path(rect, shape))
        return

    outer_path = _build_label_shape_path(rect, shape, tail_target=tail_target)
    if has_fill and fill_color is not None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(fill_color))
        painter.drawPath(outer_path)

    if has_border:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if border_style is LabelBorderStyle.DOUBLE:
            gap = max(2.2, border_width * 1.6)
            stroke_w = max(0.6, border_width * 0.65)
            double_pen = _border_pen(LabelBorderStyle.SOLID, border_color, stroke_w)
            painter.setPen(double_pen)
            painter.drawPath(outer_path)
            max_inset = min((rect.width() - 4.0) * 0.5, (rect.height() - 4.0) * 0.5)
            if max_inset >= 1.0:
                inset = min(gap, max_inset)
                inner_rect = rect.adjusted(inset, inset, -inset, -inset)
                inner_shape = LabelShape.ROUNDED if shape is LabelShape.BUBBLE else shape
                painter.drawPath(_build_label_shape_path(inner_rect, inner_shape))
        else:
            painter.setPen(_border_pen(border_style, border_color, border_width))
            painter.drawPath(outer_path)


def _draw_styled_label(
    painter: QPainter,
    rect: QRectF,
    text: str,
    style: LabelStyle,
    line_color: QColor | tuple[float, float, float],
    *,
    selected: bool = False,
    angle_deg: float = 0.0,
    anchor_pt: QPointF | None = None,
    show_leader: bool = False,
) -> None:
    """Paint a styled, optionally rotated label box with leader line and centered text."""
    if not text or rect.isEmpty():
        return

    eff_angle = effective_label_rotation_deg(style, angle_deg)
    base_line_color = _to_qcolor(line_color, alpha=255)
    eff_border_color = (
        _to_qcolor(style.border_color, alpha=255)
        if style.border_color is not None
        else base_line_color
    )
    eff_text_color = (
        _to_qcolor(style.text_color, alpha=255)
        if style.text_color is not None
        else base_line_color
    )

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setOpacity(painter.opacity() * max(0.05, min(1.0, float(style.opacity))))

    offset_dist = math.hypot(style.offset_x, style.offset_y)
    is_displaced = offset_dist > _LEADER_THRESHOLD_PT or (
        offset_dist <= 1e-6
        and anchor_pt is not None
        and _point_to_rotated_rect_distance(anchor_pt, rect, eff_angle) > _LEADER_THRESHOLD_PT
    )
    if show_leader and style.show_leader and anchor_pt is not None and is_displaced:
        exit_pt = _leader_box_exit_point(anchor_pt, rect, eff_angle)
        if exit_pt is not None:
            leader_pen = QPen(eff_border_color, 1.1, Qt.PenStyle.DashLine)
            leader_pen.setCosmetic(True)
            painter.setPen(leader_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(anchor_pt, exit_pt)
            dot_pen = QPen(eff_border_color, 0.8)
            dot_pen.setCosmetic(True)
            painter.setPen(dot_pen)
            painter.setBrush(QBrush(eff_border_color))
            painter.drawEllipse(anchor_pt, 2.2, 2.2)

    center = rect.center()
    local_rect = QRectF(
        -rect.width() * 0.5,
        -rect.height() * 0.5,
        rect.width(),
        rect.height(),
    )
    local_tail_target: QPointF | None = None
    if anchor_pt is not None:
        lx, ly = _rotate_vec(anchor_pt.x() - center.x(), anchor_pt.y() - center.y(), -eff_angle)
        local_tail_target = QPointF(lx, ly)

    painter.translate(center)
    if abs(eff_angle) > 1e-4:
        painter.rotate(eff_angle)

    fill_qcolor: QColor | None = None
    if style.bg_enabled and style.bg_opacity > 0.005:
        fill_qcolor = _to_qcolor(style.bg_color, alpha=round(style.bg_opacity * 255))

    _paint_styled_container(
        painter,
        local_rect,
        shape=style.shape,
        border_style=style.border_style,
        border_width=style.border_width,
        border_color=eff_border_color,
        fill_color=fill_qcolor,
        tail_target=local_tail_target,
    )

    if selected:
        sel_pen = QPen(QColor(25, 118, 210, 215), 1.3, Qt.PenStyle.DashLine)
        sel_pen.setCosmetic(True)
        painter.setPen(sel_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        halo_rect = local_rect.adjusted(-2.0, -2.0, 2.0, 2.0)
        if style.shape in (LabelShape.ROUNDED, LabelShape.BUBBLE):
            painter.drawRoundedRect(halo_rect, 5.0, 5.0)
        elif style.shape is LabelShape.PILL:
            r = min(halo_rect.width() * 0.5, halo_rect.height() * 0.5)
            painter.drawRoundedRect(halo_rect, r, r)
        else:
            painter.drawRect(halo_rect)

    painter.setFont(_label_font_from_style(style))
    painter.setPen(QPen(eff_text_color))
    painter.drawText(local_rect, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()


def _draw_line_cap(
    painter: QPainter,
    tip: QPointF | Point2D,
    prev_pt: QPointF | Point2D,
    cap_style: LineEndStyle,
    color: QColor | tuple[float, float, float],
    line_width: float,
) -> None:
    """Render any of the 7 ``LineEndStyle`` caps at ``tip`` oriented away from ``prev_pt``."""
    if cap_style is LineEndStyle.NONE:
        return
    tx = tip.x() if isinstance(tip, QPointF) else float(tip.x)
    ty = tip.y() if isinstance(tip, QPointF) else float(tip.y)
    px0 = prev_pt.x() if isinstance(prev_pt, QPointF) else float(prev_pt.x)
    py0 = prev_pt.y() if isinstance(prev_pt, QPointF) else float(prev_pt.y)
    dx = tx - px0
    dy = ty - py0
    seg_len = math.hypot(dx, dy)
    if seg_len <= 1e-4:
        return

    ux, uy = dx / seg_len, dy / seg_len
    nx, ny = -uy, ux
    size = max(7.0, float(line_width) * 4.8)
    qcolor = _to_qcolor(color)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if cap_style is LineEndStyle.BUTT:
        half = size * 0.65
        pen = QPen(qcolor, max(1.2, line_width))
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(
            QPointF(tx - nx * half, ty - ny * half),
            QPointF(tx + nx * half, ty + ny * half),
        )
    elif cap_style is LineEndStyle.CLOSED_ARROW:
        back = size * 1.45
        half_w = size * 0.58
        bx = tx - ux * back
        by = ty - uy * back
        pen = QPen(qcolor, max(0.8, line_width * 0.7))
        pen.setCosmetic(True)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor))
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(tx, ty),
                    QPointF(bx + nx * half_w, by + ny * half_w),
                    QPointF(bx - nx * half_w, by - ny * half_w),
                ]
            )
        )
    elif cap_style is LineEndStyle.OPEN_ARROW:
        back = size * 1.4
        half_w = size * 0.58
        bx = tx - ux * back
        by = ty - uy * back
        pen = QPen(qcolor, max(1.2, line_width))
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath(QPointF(bx + nx * half_w, by + ny * half_w))
        path.lineTo(QPointF(tx, ty))
        path.lineTo(QPointF(bx - nx * half_w, by - ny * half_w))
        painter.drawPath(path)
    elif cap_style is LineEndStyle.TICK:
        inv_sqrt2 = 0.7071067811865475
        sx = (ux - nx) * inv_sqrt2
        sy = (uy - ny) * inv_sqrt2
        half = size * 0.92
        pen = QPen(qcolor, max(1.5, line_width * 1.15))
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(
            QPointF(tx - sx * half, ty - sy * half),
            QPointF(tx + sx * half, ty + sy * half),
        )
    elif cap_style is LineEndStyle.DOT:
        radius = size * 0.44
        pen = QPen(qcolor, max(0.8, line_width * 0.5))
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor))
        painter.drawEllipse(QPointF(tx, ty), radius, radius)
    elif cap_style is LineEndStyle.DIAMOND:
        rad = size * 0.62
        pen = QPen(qcolor, max(0.8, line_width * 0.5))
        pen.setCosmetic(True)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(QBrush(qcolor))
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(tx + ux * rad, ty + uy * rad),
                    QPointF(tx + nx * rad, ty + ny * rad),
                    QPointF(tx - ux * rad, ty - uy * rad),
                    QPointF(tx - nx * rad, ty - ny * rad),
                ]
            )
        )

    painter.restore()


def _draw_arrowhead(
    painter: QPainter,
    start: QPointF,
    end: QPointF,
    color: QColor,
    size: float,
) -> None:
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    length = math.hypot(dx, dy)
    if length < 1e-3:
        return
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    left = QPointF(end.x() - ux * size + px * size * 0.45, end.y() - uy * size + py * size * 0.45)
    right = QPointF(
        end.x() - ux * size - px * size * 0.45, end.y() - uy * size - py * size * 0.45
    )
    painter.setBrush(QBrush(color))
    painter.setPen(QPen(color, 1.0))
    painter.drawPolygon(QPolygonF([end, left, right]))


class TransformableAnnotationItem(QGraphicsObject):
    """Interactive canvas item for TEXT, CALLOUT, ARROW, HIGHLIGHT, and NOTE annotations."""

    spec_changed = Signal(int, object)
    edit_requested = Signal(str, int)

    def __init__(
        self,
        uid: int,
        spec: AnnotationSpec,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._uid = uid
        self._spec = spec
        self._view_zoom: float = 1.0
        self._locked: bool = False
        self._group_id: int | None = None
        self._active_handle: str | None = None
        self._active_vertex: int | None = None
        self._hovered_handle: str | None = None
        self._rotating: bool = False
        self._rotating_label: bool = False
        self._dragging_body: bool = False
        self._dragging_label: bool = False
        self._drag_start_scene = QPointF()
        self._initial_spec = spec
        self._initial_center_scene = QPointF()
        self._initial_pointer_angle = 0.0
        self._initial_points_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._initial_rotation = float(spec.rotation)
        self._initial_label_offset: tuple[float, float] = (
            float(spec.label_style.offset_x),
            float(spec.label_style.offset_y),
        )
        self._initial_label_rotation: float = float(spec.label_style.rotation)
        self._initial_label_center = QPointF()
        self._initial_label_pointer_angle: float = 0.0
        self._initial_label_align_angle: float = 0.0
        self._label_rect = QRectF()
        self._callbacks = InteractionCallbacks()
        self._dirty_during_drag = False

        self.setFlags(
            QGraphicsObject.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsObject.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(18.0)
        self.setData(0, ("annotation", uid))
        if spec.kind is AnnotationKind.NOTE:
            self.setToolTip(spec.text)
        self._rebuild_label_rect()

    @property
    def uid(self) -> int:
        return self._uid

    @property
    def spec(self) -> AnnotationSpec:
        return self._spec

    def set_interaction_callbacks(self, callbacks: InteractionCallbacks) -> None:
        self._callbacks = callbacks

    def _tight_geometry_rect(self) -> QRectF:
        """Exact tight geometric bounds with zero phantom padding (for zero-gap edge snap)."""
        s = self._spec
        if s.kind is AnnotationKind.NOTE:
            return QRectF(s.x, s.y, 26.0, 26.0)
        if s.kind is AnnotationKind.CLOUD:
            base_verts = (
                s.points
                if len(s.points) >= 3
                else tuple(Point2D(p.x(), p.y()) for p in self._rotated_corners())
            )
            scallops = build_revision_cloud_points(base_verts)
            xs = [p.x for p in scallops]
            ys = [p.y for p in scallops]
            return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        if self._is_point_list_kind():
            xs = [p.x for p in s.points]
            ys = [p.y for p in s.points]
            return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        if self._is_rotatable_box() and abs(s.rotation) > 1e-6:
            return QPolygonF(self._rotated_corners()).boundingRect()
        return QRectF(s.x, s.y, s.width, s.height)

    def scene_content_rect(self) -> QRectF:
        return self.mapRectToScene(self._tight_geometry_rect())

    def _clear_feedback(self) -> None:
        if self._callbacks.clear_guides is not None:
            self._callbacks.clear_guides()
        if self._callbacks.hide_hud is not None:
            self._callbacks.hide_hud()

    def cancel_active_interaction(self) -> bool:
        if (
            not self._dragging_body
            and not self._dragging_label
            and self._active_handle is None
            and self._active_vertex is None
            and not self._rotating
            and not self._rotating_label
        ):
            return False
        self._dragging_body = False
        self._dragging_label = False
        self._active_handle = None
        self._active_vertex = None
        self._rotating = False
        self._rotating_label = False
        self._dirty_during_drag = False
        self.update_spec(self._initial_spec)
        if self._group_id is not None and self._callbacks.clear_group_delta is not None:
            self._callbacks.clear_group_delta(self._group_id)
        self._clear_feedback()
        if self.isSelected() and not self._locked:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        with contextlib.suppress(RuntimeError):
            self.ungrabMouse()
        return True

    @property
    def locked(self) -> bool:
        return self._locked

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self.update()

    @property
    def group_id(self) -> int | None:
        return self._group_id

    def set_group_id(self, group_id: int | None) -> None:
        self._group_id = group_id
        self.update()

    def set_view_zoom(self, zoom: float) -> None:
        clamped = max(0.05, float(zoom))
        if abs(clamped - self._view_zoom) < 1e-6:
            return
        self.prepareGeometryChange()
        self._view_zoom = clamped
        self.update()

    def _supports_line_caption(self) -> bool:
        s = self._spec
        return (
            s.kind in (AnnotationKind.LINE, AnnotationKind.ARROW, AnnotationKind.POLYLINE)
            and len(s.points) >= 2
            and bool(s.text.strip())
        )

    def _caption_anchor_point(self) -> QPointF:
        pts = self._spec.points
        if len(pts) == 2:
            return QPointF(0.5 * (pts[0].x + pts[1].x), 0.5 * (pts[0].y + pts[1].y))
        mid = pts[len(pts) // 2]
        return QPointF(mid.x, mid.y)

    def _caption_line_angle_deg(self) -> float:
        if len(self._spec.points) < 2:
            return 0.0
        return _primary_polyline_angle_deg(self._spec.points)

    def _caption_angle_deg(self) -> float:
        return effective_label_rotation_deg(
            self._spec.label_style,
            self._caption_line_angle_deg(),
        )

    def _has_label_rotate_handle(self) -> bool:
        return self._supports_line_caption() and not self._label_rect.isEmpty()

    def _label_rotate_stem_base(self) -> QPointF:
        stem_base, _ = _compute_label_rotate_handle(
            self._label_rect, self._caption_angle_deg(), self._inv_zoom()
        )
        return stem_base

    def _label_rotate_handle_pos(self) -> QPointF:
        _, handle_pos = _compute_label_rotate_handle(
            self._label_rect, self._caption_angle_deg(), self._inv_zoom()
        )
        return handle_pos

    def _rebuild_label_rect(self) -> None:
        if not self._supports_line_caption():
            self._label_rect = QRectF()
            return
        self._label_rect = _compute_styled_label_rect(
            self._spec.text.strip(),
            self._caption_anchor_point(),
            self._spec.label_style,
            angle_deg=self._caption_line_angle_deg(),
        )

    def _hit_test_label(self, pos: QPointF) -> bool:
        if not self._supports_line_caption() or self._label_rect.isEmpty():
            return False
        return _point_in_rotated_rect(pos, self._label_rect, self._caption_angle_deg())

    def update_spec(self, new_spec: AnnotationSpec) -> None:
        self.prepareGeometryChange()
        self._spec = new_spec
        if new_spec.kind is AnnotationKind.NOTE:
            self.setToolTip(new_spec.text)
        self._rebuild_label_rect()
        self.update()

    def itemChange(  # noqa: N802
        self,
        change: QGraphicsObject.GraphicsItemChange,
        value: object,
    ) -> object:
        if change == QGraphicsObject.GraphicsItemChange.ItemSelectedHasChanged:
            self.prepareGeometryChange()
            self.update()
        return super().itemChange(change, value)

    def _inv_zoom(self) -> float:
        return 1.0 / self._view_zoom

    def _is_rotatable_box(self) -> bool:
        s = self._spec
        if s.kind in (
            AnnotationKind.TEXT,
            AnnotationKind.TYPEWRITER,
            AnnotationKind.CALLOUT,
            AnnotationKind.RECT,
            AnnotationKind.ELLIPSE,
        ):
            return True
        return s.kind in (AnnotationKind.POLYGON, AnnotationKind.CLOUD) and len(s.points) < 3

    def _is_vertex_editable(self) -> bool:
        s = self._spec
        if s.kind in (AnnotationKind.ARROW, AnnotationKind.LINE) and len(s.points) == 2:
            return True
        if s.kind is AnnotationKind.POLYLINE and len(s.points) >= 2:
            return True
        return (
            s.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH)
            and len(s.points) == 2
        )

    def _is_box_resizable(self) -> bool:
        s = self._spec
        if s.kind in (
            AnnotationKind.TEXT,
            AnnotationKind.TYPEWRITER,
            AnnotationKind.CALLOUT,
            AnnotationKind.RECT,
            AnnotationKind.ELLIPSE,
            AnnotationKind.POLYGON,
            AnnotationKind.CLOUD,
        ):
            return True
        return (
            s.kind
            in (
                AnnotationKind.HIGHLIGHT,
                AnnotationKind.UNDERLINE,
                AnnotationKind.STRIKETHROUGH,
            )
            and len(s.points) < 2
        )

    def _supports_rotation(self) -> bool:
        s = self._spec
        if s.kind in (
            AnnotationKind.TEXT,
            AnnotationKind.TYPEWRITER,
            AnnotationKind.CALLOUT,
            AnnotationKind.RECT,
            AnnotationKind.ELLIPSE,
            AnnotationKind.POLYGON,
            AnnotationKind.CLOUD,
            AnnotationKind.LINE,
            AnnotationKind.ARROW,
            AnnotationKind.POLYLINE,
        ):
            return True
        return (
            s.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH)
            and len(s.points) == 2
        )

    def _is_point_list_kind(self) -> bool:
        s = self._spec
        if s.kind in (
            AnnotationKind.ARROW,
            AnnotationKind.LINE,
            AnnotationKind.PENCIL,
            AnnotationKind.POLYLINE,
        ):
            return len(s.points) >= 2
        if s.kind is AnnotationKind.HIGHLIGHT and len(s.points) >= 2:
            return True
        if s.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH):
            return len(s.points) >= 2
        return s.kind in (AnnotationKind.POLYGON, AnnotationKind.CLOUD) and len(s.points) >= 3

    def _box_center(self, spec: AnnotationSpec | None = None) -> QPointF:
        s = self._spec if spec is None else spec
        return QPointF(s.x + s.width * 0.5, s.y + s.height * 0.5)

    def _to_box_local(self, pos: QPointF, spec: AnnotationSpec | None = None) -> QPointF:
        s = self._spec if spec is None else spec
        c = self._box_center(s)
        lx, ly = _rotate_vec(pos.x() - c.x(), pos.y() - c.y(), -s.rotation)
        return QPointF(lx, ly)

    def _from_box_local(self, local: QPointF, spec: AnnotationSpec | None = None) -> QPointF:
        s = self._spec if spec is None else spec
        c = self._box_center(s)
        sx, sy = _rotate_vec(local.x(), local.y(), s.rotation)
        return QPointF(c.x() + sx, c.y() + sy)

    def _rotated_corners(self) -> list[QPointF]:
        s = self._spec
        hw, hh = s.width * 0.5, s.height * 0.5
        return [
            self._from_box_local(QPointF(-hw, -hh)),
            self._from_box_local(QPointF(hw, -hh)),
            self._from_box_local(QPointF(hw, hh)),
            self._from_box_local(QPointF(-hw, hh)),
        ]

    def _rotate_stem_base(self) -> QPointF:
        s = self._spec
        inv = self._inv_zoom()
        if self._is_rotatable_box():
            return self._from_box_local(
                QPointF(0.0, -(s.height * 0.5 + (_HANDLE_OUTSET + _HANDLE_HALF) * inv))
            )
        if (
            s.kind
            in (
                AnnotationKind.LINE,
                AnnotationKind.ARROW,
                AnnotationKind.UNDERLINE,
                AnnotationKind.STRIKETHROUGH,
            )
            and len(s.points) == 2
        ):
            p0, p1 = s.points
            return QPointF((p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5)
        r = self._box_rect()
        if self._is_box_resizable():
            return QPointF(r.center().x(), r.top() - (_HANDLE_OUTSET + _HANDLE_HALF) * inv)
        return QPointF(r.center().x(), r.top())

    def _rotate_handle_pos(self) -> QPointF:
        inv = self._inv_zoom()
        offset = _ROTATE_OFFSET * inv
        min_sep = (_ROTATE_HIT_RADIUS + _LABEL_ROTATE_HIT_RADIUS + 4.0) * inv
        s = self._spec
        if self._is_rotatable_box():
            return self._from_box_local(QPointF(0.0, -s.height * 0.5 - offset))
        if (
            s.kind
            in (
                AnnotationKind.LINE,
                AnnotationKind.ARROW,
                AnnotationKind.UNDERLINE,
                AnnotationKind.STRIKETHROUGH,
            )
            and len(s.points) == 2
        ):
            p0, p1 = s.points
            mx = (p0.x + p1.x) * 0.5
            my = (p0.y + p1.y) * 0.5
            dx, dy = p1.x - p0.x, p1.y - p0.y
            length = math.hypot(dx, dy)
            if length > 1e-6:
                nx, ny = -dy / length, dx / length
                if ny > 0.0:
                    nx, ny = -nx, -ny
            else:
                nx, ny = 0.0, -1.0
            if (
                self._has_label_rotate_handle()
                and math.hypot(s.label_style.offset_x, s.label_style.offset_y)
                <= _LEADER_THRESHOLD_PT
            ):
                eff_angle = self._caption_angle_deg()
                max_proj = 0.0
                for corner in _rotated_rect_polygon(self._label_rect, eff_angle):
                    proj = (corner.x() - mx) * nx + (corner.y() - my) * ny + 4.0 * inv
                    if proj > max_proj:
                        max_proj = proj
                lr = self._label_rotate_handle_pos()
                lr_proj = (
                    (lr.x() - mx) * nx + (lr.y() - my) * ny + _LABEL_ROTATE_HIT_RADIUS * inv
                )
                max_proj = max(max_proj, lr_proj)
                offset = max(offset, max_proj + (_ROTATE_HIT_RADIUS + 4.0) * inv)
            rot_pt = QPointF(mx + nx * offset, my + ny * offset)
            if self._has_label_rotate_handle():
                lr = self._label_rotate_handle_pos()
                if math.hypot(rot_pt.x() - lr.x(), rot_pt.y() - lr.y()) < min_sep:
                    lr_proj = (lr.x() - mx) * nx + (lr.y() - my) * ny
                    offset = max(offset, lr_proj + min_sep)
                    rot_pt = QPointF(mx + nx * offset, my + ny * offset)
            return rot_pt
        r = self._box_rect()
        rot_pt = QPointF(r.center().x(), r.top() - offset)
        if self._has_label_rotate_handle():
            lr = self._label_rotate_handle_pos()
            if math.hypot(rot_pt.x() - lr.x(), rot_pt.y() - lr.y()) < min_sep:
                rot_pt = QPointF(r.center().x(), min(rot_pt.y(), lr.y() - min_sep))
        return rot_pt

    def _box_rect(self) -> QRectF:
        s = self._spec
        if s.kind is AnnotationKind.NOTE:
            return QRectF(s.x, s.y, 26.0, 26.0)
        if self._is_point_list_kind():
            xs = [p.x for p in s.points]
            ys = [p.y for p in s.points]
            return QRectF(
                min(xs),
                min(ys),
                max(xs) - min(xs),
                max(ys) - min(ys),
            )
        return QRectF(s.x, s.y, s.width, s.height)

    def _resize_handle_anchors(self) -> dict[str, QPointF]:
        if self._is_rotatable_box():
            hw, hh = self._spec.width * 0.5, self._spec.height * 0.5
            return {
                name: self._from_box_local(QPointF(nx * hw, ny * hh))
                for name, (nx, ny) in _HANDLE_NORMALS.items()
            }
        r = self._box_rect()
        cx, cy = r.center().x(), r.center().y()
        hw, hh = r.width() * 0.5, r.height() * 0.5
        return {
            name: QPointF(cx + nx * hw, cy + ny * hh)
            for name, (nx, ny) in _HANDLE_NORMALS.items()
        }

    def _resize_handles(self) -> dict[str, QPointF]:
        outset = _HANDLE_OUTSET * self._inv_zoom()
        if self._is_rotatable_box():
            hw, hh = self._spec.width * 0.5, self._spec.height * 0.5
            return {
                name: self._from_box_local(
                    QPointF(nx * (hw + outset), ny * (hh + outset))
                )
                for name, (nx, ny) in _HANDLE_NORMALS.items()
            }
        r = self._box_rect()
        cx, cy = r.center().x(), r.center().y()
        hw, hh = r.width() * 0.5, r.height() * 0.5
        return {
            name: QPointF(cx + nx * (hw + outset), cy + ny * (hh + outset))
            for name, (nx, ny) in _HANDLE_NORMALS.items()
        }

    def _corner_handles(self) -> dict[str, QPointF]:
        all_h = self._resize_handles()
        return {k: all_h[k] for k in ("nw", "ne", "se", "sw")}

    def _hit_test_handle(self, pos: QPointF) -> tuple[str, str | int] | None:
        if not self.isSelected() or self._locked:
            return None
        inv = self._inv_zoom()
        hh = _HANDLE_HIT_HALF * inv
        anchor_hit = (_HANDLE_HALF + 2.0) * inv
        if self._supports_rotation():
            rot_pt = self._rotate_handle_pos()
            if math.hypot(pos.x() - rot_pt.x(), pos.y() - rot_pt.y()) <= _ROTATE_HIT_RADIUS * inv:
                return ("rotate", "rotate")
        if self._spec.kind is AnnotationKind.CALLOUT and self._spec.anchor is not None:
            a = self._spec.anchor
            if math.hypot(pos.x() - a.x, pos.y() - a.y) <= hh:
                return ("anchor", "anchor")
        if self._is_vertex_editable():
            best_v: int | None = None
            best_v_dist = float("inf")
            for idx, pt in enumerate(self._spec.points):
                if abs(pos.x() - pt.x) <= hh and abs(pos.y() - pt.y) <= hh:
                    dist = math.hypot(pos.x() - pt.x, pos.y() - pt.y)
                    if dist < best_v_dist:
                        best_v_dist = dist
                        best_v = idx
            if best_v is not None:
                return ("vertex", best_v)
        if self._is_box_resizable():
            best_name: str | None = None
            best_dist = float("inf")
            if self._is_rotatable_box():
                lp = self._to_box_local(pos)
                hw, h_half_box = self._spec.width * 0.5, self._spec.height * 0.5
                outset = _HANDLE_OUTSET * inv
                for name, (nx, ny) in _HANDLE_NORMALS.items():
                    ax, ay = nx * hw, ny * h_half_box
                    hx, hy = nx * (hw + outset), ny * (h_half_box + outset)
                    in_hc = abs(lp.x() - hx) <= hh and abs(lp.y() - hy) <= hh
                    in_anchor = (
                        abs(lp.x() - ax) <= anchor_hit and abs(lp.y() - ay) <= anchor_hit
                    )
                    if in_hc or in_anchor:
                        dist = min(
                            math.hypot(lp.x() - hx, lp.y() - hy),
                            math.hypot(lp.x() - ax, lp.y() - ay),
                        )
                        if dist < best_dist:
                            best_dist = dist
                            best_name = name
            else:
                handles = self._resize_handles()
                anchors = self._resize_handle_anchors()
                for name, hp in handles.items():
                    ap = anchors[name]
                    in_hc = abs(pos.x() - hp.x()) <= hh and abs(pos.y() - hp.y()) <= hh
                    in_anchor = (
                        abs(pos.x() - ap.x()) <= anchor_hit
                        and abs(pos.y() - ap.y()) <= anchor_hit
                    )
                    if in_hc or in_anchor:
                        dist = min(
                            math.hypot(pos.x() - hp.x(), pos.y() - hp.y()),
                            math.hypot(pos.x() - ap.x(), pos.y() - ap.y()),
                        )
                        if dist < best_dist:
                            best_dist = dist
                            best_name = name
            if best_name is not None:
                return ("resize", best_name)
        if self._has_label_rotate_handle():
            lr = self._label_rotate_handle_pos()
            if math.hypot(pos.x() - lr.x(), pos.y() - lr.y()) <= _LABEL_ROTATE_HIT_RADIUS * inv:
                return ("label_rotate", "label_rotate")
        return None

    def boundingRect(self) -> QRectF:  # noqa: N802
        inv = self._inv_zoom()
        if self._is_rotatable_box():
            pts = self._rotated_corners()
            pts.append(self._rotate_handle_pos())
            r = QPolygonF(pts).boundingRect()
        else:
            r = self._box_rect()
            if self._supports_rotation():
                rp = self._rotate_handle_pos()
                r = r.united(QRectF(rp.x() - 2.0, rp.y() - 2.0, 4.0, 4.0))
        if self._spec.kind is AnnotationKind.CALLOUT and self._spec.anchor is not None:
            r = r.united(QRectF(self._spec.anchor.x - 4.0, self._spec.anchor.y - 4.0, 8.0, 8.0))
        if not self._label_rect.isEmpty():
            style = self._spec.label_style
            eff_angle = self._caption_angle_deg()
            extra_bottom = 8.0 if style.shape is LabelShape.BUBBLE else 0.0
            label_poly = _rotated_rect_polygon(
                self._label_rect, eff_angle, extra_bottom=extra_bottom
            )
            r = r.united(label_poly.boundingRect())
            lr = self._label_rotate_handle_pos()
            lr_pad = (_LABEL_ROTATE_HIT_RADIUS + 4.0) * inv
            r = r.united(QRectF(lr.x() - lr_pad, lr.y() - lr_pad, lr_pad * 2.0, lr_pad * 2.0))
            if (
                style.show_leader
                and math.hypot(style.offset_x, style.offset_y) > _LEADER_THRESHOLD_PT
            ):
                anchor = self._caption_anchor_point()
                r = r.united(QRectF(anchor.x() - 4.0, anchor.y() - 4.0, 8.0, 8.0))
        pad = max(
            16.0,
            self._spec.line_width * 6.5,
            self._spec.line_width * 0.5 + 8.0 * inv,
            (_HANDLE_OUTSET + _HANDLE_HIT_HALF + 10.0) * inv,
        )
        return r.adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:  # noqa: N802
        inv = self._inv_zoom()
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        s = self._spec
        if (
            s.kind
            in (
                AnnotationKind.HIGHLIGHT,
                AnnotationKind.PENCIL,
                AnnotationKind.POLYLINE,
                AnnotationKind.ARROW,
                AnnotationKind.LINE,
                AnnotationKind.UNDERLINE,
                AnnotationKind.STRIKETHROUGH,
            )
            and len(s.points) >= 2
        ):
            stroke_path = QPainterPath(QPointF(s.points[0].x, s.points[0].y))
            for pt in s.points[1:]:
                stroke_path.lineTo(QPointF(pt.x, pt.y))
            stroke_w = max(16.0 * inv, s.line_width + 12.0 * inv)
            stroker = QPainterPathStroker()
            stroker.setWidth(stroke_w)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            stroked = stroker.createStroke(stroke_path)
            stroked.setFillRule(Qt.FillRule.WindingFill)
            if stroked.isEmpty():
                p0 = s.points[0]
                path = _unite_ellipse(path, QPointF(p0.x, p0.y), stroke_w * 0.5, stroke_w * 0.5)
            else:
                path = _unite_path(path, stroked)
        elif s.kind in (AnnotationKind.POLYGON, AnnotationKind.CLOUD) and len(s.points) >= 3:
            poly_path = QPainterPath()
            poly_path.setFillRule(Qt.FillRule.WindingFill)
            poly_path.addPolygon(QPolygonF([QPointF(p.x, p.y) for p in s.points]))
            poly_path.closeSubpath()
            stroker = QPainterPathStroker()
            stroker.setWidth(max(14.0 * inv, s.line_width + 10.0 * inv))
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            path = _unite_path(path, poly_path)
            path = _unite_path(path, stroker.createStroke(poly_path))
        elif self._is_rotatable_box():
            path.addPolygon(QPolygonF(self._rotated_corners()))
        else:
            rect = self._box_rect()
            if s.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH):
                min_h = 14.0 * inv
                if rect.height() < min_h:
                    y_mid = (
                        rect.bottom() - 1.5
                        if s.kind is AnnotationKind.UNDERLINE
                        else rect.center().y()
                    )
                    rect = QRectF(rect.left(), y_mid - min_h * 0.5, rect.width(), min_h)
            path.addRect(rect)
        if not self._label_rect.isEmpty():
            eff_angle = self._caption_angle_deg()
            lbl_path = QPainterPath()
            lbl_path.addPolygon(_rotated_rect_polygon(self._label_rect, eff_angle))
            lbl_path.closeSubpath()
            path = _unite_path(path, lbl_path)
            style = s.label_style
            if (
                style.show_leader
                and math.hypot(style.offset_x, style.offset_y) > _LEADER_THRESHOLD_PT
            ):
                anchor = self._caption_anchor_point()
                exit_pt = _leader_box_exit_point(anchor, self._label_rect, eff_angle)
                if exit_pt is not None:
                    leader_p = QPainterPath(anchor)
                    leader_p.lineTo(exit_pt)
                    l_stroker = QPainterPathStroker()
                    l_stroker.setWidth(max(6.0 * inv, 4.0))
                    path = _unite_path(path, l_stroker.createStroke(leader_p))
        if s.kind is AnnotationKind.CALLOUT and s.anchor is not None:
            leader = QPainterPath(QPointF(s.anchor.x, s.anchor.y))
            leader.lineTo(self._box_rect().center())
            leader_stroker = QPainterPathStroker()
            leader_stroker.setWidth(max(14.0 * inv, s.line_width + 10.0 * inv))
            leader_stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            leader_stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            leader_hit = leader_stroker.createStroke(leader)
            if not leader_hit.isEmpty():
                path = _unite_path(path, leader_hit)
            else:
                path = _unite_ellipse(path, QPointF(s.anchor.x, s.anchor.y), 7.0 * inv, 7.0 * inv)
        if self.isSelected() and not self._locked:
            hh = _HANDLE_HIT_HALF * inv
            anchor_hit = (_HANDLE_HALF + 2.0) * inv
            if self._is_vertex_editable():
                for pt in s.points:
                    path = _unite_rect(
                        path, QRectF(pt.x - hh, pt.y - hh, hh * 2.0, hh * 2.0)
                    )
            if self._is_box_resizable():
                for hp in self._resize_handles().values():
                    path = _unite_rect(
                        path, QRectF(hp.x() - hh, hp.y() - hh, hh * 2.0, hh * 2.0)
                    )
                for ap in self._resize_handle_anchors().values():
                    path = _unite_rect(
                        path,
                        QRectF(
                            ap.x() - anchor_hit,
                            ap.y() - anchor_hit,
                            anchor_hit * 2.0,
                            anchor_hit * 2.0,
                        ),
                    )
            if self._supports_rotation():
                rot_pt = self._rotate_handle_pos()
                rot_hit = _ROTATE_HIT_RADIUS * inv
                path = _unite_ellipse(path, rot_pt, rot_hit, rot_hit)
            if self._has_label_rotate_handle():
                lr = self._label_rotate_handle_pos()
                lr_hit = _LABEL_ROTATE_HIT_RADIUS * inv
                path = _unite_ellipse(path, lr, lr_hit, lr_hit)
            if s.kind is AnnotationKind.CALLOUT and s.anchor is not None:
                a = s.anchor
                path = _unite_ellipse(path, QPointF(a.x, a.y), hh, hh)
        return path

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        _ = (option, widget)
        s = self._spec
        r, g, b = (round(c * 255) for c in s.color)
        stroke = QColor(r, g, b, round(s.opacity * 255))
        inv = self._inv_zoom()
        selected = self.isSelected()
        sel_color = QColor(120, 120, 120) if self._locked else QColor(25, 118, 210)

        if s.kind is AnnotationKind.HIGHLIGHT:
            fr, fg, fb = (round(c * 255) for c in (s.fill_color or (1.0, 0.92, 0.2)))
            hl_color = QColor(fr, fg, fb, round(s.opacity * 255))
            if len(s.points) >= 2:
                stroke_path = QPainterPath(QPointF(s.points[0].x, s.points[0].y))
                for pt in s.points[1:]:
                    stroke_path.lineTo(QPointF(pt.x, pt.y))
                hl_pen = QPen(hl_color, s.line_width, Qt.PenStyle.SolidLine)
                hl_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                hl_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(hl_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(stroke_path)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(hl_color))
                painter.drawRect(self._box_rect())

        elif s.kind in (AnnotationKind.ARROW, AnnotationKind.LINE) and len(s.points) == 2:
            p0 = QPointF(s.points[0].x, s.points[0].y)
            p1 = QPointF(s.points[1].x, s.points[1].y)
            pen_style = Qt.PenStyle.SolidLine
            if s.line_style is LineStyle.DASHED:
                pen_style = Qt.PenStyle.DashLine
            elif s.line_style is LineStyle.DOTTED:
                pen_style = Qt.PenStyle.DotLine
            pen = QPen(stroke, s.line_width, pen_style)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if s.line_style is LineStyle.WAVY:
                painter.drawPath(_build_wavy_path(s.points, s.line_width))
            elif s.line_style is LineStyle.DOUBLE:
                pl, pr = _build_double_paths(s.points, s.line_width)
                painter.drawPath(pl)
                painter.drawPath(pr)
            else:
                painter.drawLine(p0, p1)
            start_cap, end_cap = effective_line_caps(s)
            if start_cap is not LineEndStyle.NONE:
                _draw_line_cap(painter, p0, p1, start_cap, stroke, s.line_width)
            if end_cap is not LineEndStyle.NONE:
                _draw_line_cap(painter, p1, p0, end_cap, stroke, s.line_width)
            if self._supports_line_caption() and not self._label_rect.isEmpty():
                _draw_styled_label(
                    painter,
                    self._label_rect,
                    s.text.strip(),
                    s.label_style,
                    s.color,
                    selected=selected,
                    angle_deg=self._caption_line_angle_deg(),
                    anchor_pt=self._caption_anchor_point(),
                    show_leader=s.label_style.show_leader,
                )

        elif s.kind is AnnotationKind.PENCIL and len(s.points) >= 2:
            stroke_path = QPainterPath(QPointF(s.points[0].x, s.points[0].y))
            for pt in s.points[1:]:
                stroke_path.lineTo(QPointF(pt.x, pt.y))
            pen = QPen(stroke, s.line_width, Qt.PenStyle.SolidLine)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(stroke_path)

        elif s.kind is AnnotationKind.POLYLINE and len(s.points) >= 2:
            pen_style = (
                Qt.PenStyle.DashLine
                if s.line_style is LineStyle.DASHED
                else Qt.PenStyle.DotLine
                if s.line_style is LineStyle.DOTTED
                else Qt.PenStyle.SolidLine
            )
            pen = QPen(stroke, s.line_width, pen_style)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if s.line_style is LineStyle.WAVY:
                painter.drawPath(_build_wavy_path(s.points, s.line_width))
            elif s.line_style is LineStyle.DOUBLE:
                pl, pr = _build_double_paths(s.points, s.line_width)
                painter.drawPath(pl)
                painter.drawPath(pr)
            else:
                path = QPainterPath(QPointF(s.points[0].x, s.points[0].y))
                for pt in s.points[1:]:
                    path.lineTo(QPointF(pt.x, pt.y))
                painter.drawPath(path)
            start_cap, end_cap = effective_line_caps(s)
            if start_cap is not LineEndStyle.NONE or end_cap is not LineEndStyle.NONE:
                start_ref, end_ref = _polyline_end_neighbors(s.points)
                if start_cap is not LineEndStyle.NONE and start_ref is not None:
                    _draw_line_cap(
                        painter,
                        QPointF(s.points[0].x, s.points[0].y),
                        QPointF(start_ref.x, start_ref.y),
                        start_cap,
                        stroke,
                        s.line_width,
                    )
                if end_cap is not LineEndStyle.NONE and end_ref is not None:
                    _draw_line_cap(
                        painter,
                        QPointF(s.points[-1].x, s.points[-1].y),
                        QPointF(end_ref.x, end_ref.y),
                        end_cap,
                        stroke,
                        s.line_width,
                    )
            if self._supports_line_caption() and not self._label_rect.isEmpty():
                _draw_styled_label(
                    painter,
                    self._label_rect,
                    s.text.strip(),
                    s.label_style,
                    s.color,
                    selected=selected,
                    angle_deg=self._caption_line_angle_deg(),
                    anchor_pt=self._caption_anchor_point(),
                    show_leader=s.label_style.show_leader,
                )

        elif s.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH):
            pen = QPen(stroke, max(1.5, s.line_width))
            pen.setCosmetic(True)
            painter.setPen(pen)
            if len(s.points) == 2:
                painter.drawLine(
                    QPointF(s.points[0].x, s.points[0].y),
                    QPointF(s.points[1].x, s.points[1].y),
                )
            else:
                rect = self._box_rect()
                y_line = (
                    rect.bottom() - 1.5
                    if s.kind is AnnotationKind.UNDERLINE
                    else rect.center().y()
                )
                painter.drawLine(QPointF(rect.left(), y_line), QPointF(rect.right(), y_line))

        elif s.kind in (
            AnnotationKind.RECT,
            AnnotationKind.ELLIPSE,
            AnnotationKind.POLYGON,
            AnnotationKind.CLOUD,
        ):
            pen_style = (
                Qt.PenStyle.DashLine
                if s.line_style is LineStyle.DASHED
                else Qt.PenStyle.DotLine
                if s.line_style is LineStyle.DOTTED
                else Qt.PenStyle.SolidLine
            )
            shape_pen = QPen(stroke, s.line_width, pen_style)
            shape_pen.setCosmetic(True)
            painter.setPen(shape_pen)
            if s.fill_color is not None and s.bg_opacity > 0.01:
                fr, fg, fb = (round(c * 255) for c in s.fill_color)
                painter.setBrush(QBrush(QColor(fr, fg, fb, round(s.bg_opacity * 255))))
            else:
                painter.setBrush(Qt.BrushStyle.NoBrush)

            if s.kind in (AnnotationKind.RECT, AnnotationKind.ELLIPSE):
                center = self._box_center()
                local_rect = QRectF(-s.width * 0.5, -s.height * 0.5, s.width, s.height)
                painter.save()
                painter.translate(center)
                painter.rotate(s.rotation)
                if s.kind is AnnotationKind.RECT:
                    painter.drawRect(local_rect)
                else:
                    painter.drawEllipse(local_rect)
                painter.restore()
            elif s.kind is AnnotationKind.POLYGON:
                if len(s.points) >= 3:
                    poly_pts = s.points
                elif s.sides >= 3:
                    poly_pts = regular_polygon_points(
                        s.x + s.width * 0.5,
                        s.y + s.height * 0.5,
                        s.width * 0.5,
                        s.height * 0.5,
                        s.sides,
                        s.rotation,
                    )
                else:
                    c_pts = self._rotated_corners()
                    poly_pts = tuple(Point2D(p.x(), p.y()) for p in c_pts)
                painter.drawPolygon(QPolygonF([QPointF(p.x, p.y) for p in poly_pts]))
            else:  # CLOUD
                base_verts = (
                    s.points
                    if len(s.points) >= 3
                    else tuple(Point2D(p.x(), p.y()) for p in self._rotated_corners())
                )
                scallops = build_revision_cloud_points(base_verts)
                painter.drawPolygon(QPolygonF([QPointF(p.x, p.y) for p in scallops]))

        elif s.kind is AnnotationKind.NOTE:
            rect = self._box_rect()
            painter.setPen(QPen(QColor(180, 140, 20), 1.4))
            painter.setBrush(QBrush(QColor(255, 240, 130, 245)))
            painter.drawRoundedRect(rect, 3.0, 3.0)
            painter.setPen(QPen(QColor(90, 70, 10), 1.2))
            painter.drawLine(
                QPointF(rect.left() + 5, rect.top() + 8), QPointF(rect.right() - 5, rect.top() + 8)
            )
            painter.drawLine(
                QPointF(rect.left() + 5, rect.top() + 14),
                QPointF(rect.right() - 5, rect.top() + 14),
            )
            painter.drawLine(
                QPointF(rect.left() + 5, rect.top() + 20),
                QPointF(rect.right() - 9, rect.top() + 20),
            )

        else:  # TEXT, TYPEWRITER, or CALLOUT
            rect = self._box_rect()
            center = self._box_center()
            local_rect = QRectF(-s.width * 0.5, -s.height * 0.5, s.width, s.height)
            is_typewriter = s.kind is AnnotationKind.TYPEWRITER
            fill_rgb = s.fill_color or (1.0, 1.0, 0.92 if s.kind is AnnotationKind.TEXT else 0.85)
            fr, fg, fb = (round(c * 255) for c in fill_rgb)
            if s.kind is AnnotationKind.CALLOUT and s.anchor is not None:
                a_pt = QPointF(s.anchor.x, s.anchor.y)
                attach_pt = _leader_box_exit_point(a_pt, rect, s.rotation) or rect.center()
                leader_pen = QPen(stroke, s.line_width)
                leader_pen.setCosmetic(True)
                painter.setPen(leader_pen)
                painter.drawLine(a_pt, attach_pt)
                _draw_arrowhead(painter, attach_pt, a_pt, stroke, max(7.0, s.line_width * 4.0))
            painter.save()
            painter.translate(center)
            painter.rotate(s.rotation)
            ls = s.label_style
            if not is_typewriter:
                eff_border_color = (
                    _to_qcolor(ls.border_color, alpha=round(s.opacity * 255))
                    if ls.border_color is not None
                    else stroke
                )
                fill_qcolor = (
                    QColor(fr, fg, fb, round(s.bg_opacity * s.opacity * 255))
                    if (ls.bg_enabled and s.bg_opacity > 0.01)
                    else None
                )
                local_tail_target: QPointF | None = None
                if s.kind is AnnotationKind.CALLOUT and s.anchor is not None:
                    lx, ly = _rotate_vec(
                        s.anchor.x - center.x(), s.anchor.y - center.y(), -s.rotation
                    )
                    local_tail_target = QPointF(lx, ly)
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                _paint_styled_container(
                    painter,
                    local_rect,
                    shape=ls.shape,
                    border_style=ls.border_style,
                    border_width=s.line_width,
                    border_color=eff_border_color,
                    fill_color=fill_qcolor,
                    tail_target=local_tail_target,
                )
                painter.restore()
            font = QFont(s.font_family or "Arial")
            font.setPointSizeF(max(6.0, s.font_size))
            font.setBold(s.bold)
            font.setItalic(s.italic)
            font.setUnderline(s.underline)
            align_map = {
                TextAlign.LEFT: Qt.AlignmentFlag.AlignLeft,
                TextAlign.CENTER: Qt.AlignmentFlag.AlignHCenter,
                TextAlign.RIGHT: Qt.AlignmentFlag.AlignRight,
                TextAlign.JUSTIFY: Qt.AlignmentFlag.AlignJustify,
            }
            h_align = align_map.get(s.text_align, Qt.AlignmentFlag.AlignLeft)
            pad_x = 4.0
            pad_y = 2.0
            if not is_typewriter:
                if ls.shape is LabelShape.HEXAGON:
                    pad_x = min(s.height * 0.45, s.width * 0.22) + 4.0
                elif ls.shape is LabelShape.PILL:
                    pad_x = min(s.height * 0.35, s.width * 0.2) + 4.0
                if ls.border_style is LabelBorderStyle.DOUBLE:
                    pad_x += 2.5
                    pad_y += 2.0
                pad_x = min(pad_x, max(2.0, (s.width - 8.0) * 0.5))
                pad_y = min(pad_y, max(1.0, (s.height - 6.0) * 0.5))
            text_rect = local_rect.adjusted(pad_x, pad_y, -pad_x, -pad_y)
            if s.rich_html:
                doc = QTextDocument()
                doc.setDefaultFont(font)
                doc.setDocumentMargin(0.0)
                opt = QTextOption()
                opt.setAlignment(h_align)
                opt.setWrapMode(QTextOption.WrapMode.WordWrap)
                doc.setDefaultTextOption(opt)
                doc.setHtml(s.rich_html)
                doc.setTextWidth(max(12.0, text_rect.width()))
                painter.save()
                painter.translate(text_rect.topLeft())
                painter.setClipRect(QRectF(0.0, 0.0, text_rect.width(), text_rect.height()))
                doc.drawContents(painter)
                painter.restore()
            else:
                painter.setFont(font)
                painter.setPen(QPen(stroke))
                painter.drawText(
                    text_rect,
                    h_align | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                    s.text or "",
                )
                if s.underline and s.underline_color is not None and (s.text or "").strip():
                    ur, ug, ub = (round(c * 255) for c in s.underline_color)
                    fm = QFontMetricsF(font)
                    line_y = text_rect.top() + fm.ascent() + 1.5
                    u_pen = QPen(QColor(ur, ug, ub), max(1.0, s.font_size * 0.08))
                    painter.setPen(u_pen)
                    painter.drawLine(
                        QPointF(text_rect.left(), line_y),
                        QPointF(
                            min(text_rect.right(), text_rect.left() + fm.horizontalAdvance(s.text)),
                            line_y,
                        ),
                    )
            painter.restore()

        if selected:
            h_half = _HANDLE_HALF * inv
            dash = QPen(sel_color, 1.2, Qt.PenStyle.DashLine)
            dash.setCosmetic(True)
            painter.setPen(dash)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if s.kind in (AnnotationKind.ARROW, AnnotationKind.LINE) and len(s.points) == 2:
                half_w = max(4.0, s.line_width * 0.5 + 3.0) * inv
                corners = oriented_segment_outline(s.points[0], s.points[1], half_w)
                painter.drawPolygon(QPolygonF([QPointF(c.x, c.y) for c in corners]))
            elif s.kind in (
                AnnotationKind.HIGHLIGHT,
                AnnotationKind.PENCIL,
                AnnotationKind.POLYLINE,
            ) and len(s.points) >= 2:
                stroke_path = QPainterPath(QPointF(s.points[0].x, s.points[0].y))
                for pt in s.points[1:]:
                    stroke_path.lineTo(QPointF(pt.x, pt.y))
                painter.drawPath(stroke_path)
            elif self._is_rotatable_box():
                painter.drawPolygon(QPolygonF(self._rotated_corners()))
            else:
                painter.drawRect(self._box_rect())
            if not self._locked:
                hover_fill = QColor(219, 234, 254)
                if self._is_vertex_editable():
                    for idx, pt in enumerate(s.points):
                        _draw_vertex_handle(
                            painter,
                            QPointF(pt.x, pt.y),
                            h_half,
                            inv,
                            accent=sel_color,
                            is_hovered=self._hovered_handle == f"v{idx}",
                        )
                elif self._is_box_resizable():
                    box_rot = float(s.rotation) if self._is_rotatable_box() else 0.0
                    for name, pt in self._resize_handles().items():
                        _draw_box_handle(
                            painter,
                            pt,
                            h_half,
                            accent=sel_color,
                            hover_fill=hover_fill,
                            is_hovered=self._hovered_handle == name,
                            angle_deg=box_rot,
                        )
                if self._supports_rotation():
                    _draw_rotate_handle(
                        painter,
                        self._rotate_stem_base(),
                        self._rotate_handle_pos(),
                        _ROTATE_RADIUS * inv,
                        inv,
                        accent=sel_color,
                        hover_fill=QColor(30, 82, 142),
                        is_hovered=self._hovered_handle == "rotate",
                    )
                if self._has_label_rotate_handle():
                    _draw_rotate_handle(
                        painter,
                        self._label_rotate_stem_base(),
                        self._label_rotate_handle_pos(),
                        _LABEL_ROTATE_RADIUS * inv,
                        inv,
                        accent=QColor(0, 145, 136),
                        hover_fill=QColor(0, 115, 108),
                        is_hovered=self._hovered_handle == "label_rotate",
                        draw_arc_hint=True,
                    )
                if s.kind is AnnotationKind.CALLOUT and s.anchor is not None:
                    _draw_anchor_handle(
                        painter,
                        QPointF(s.anchor.x, s.anchor.y),
                        h_half,
                        inv,
                        accent=sel_color,
                        is_hovered=self._hovered_handle == "anchor",
                    )

    def hoverMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        hit = self._hit_test_handle(event.pos())
        new_hover: str | None = None
        if hit is not None:
            h_kind, h_val = hit
            if h_kind == "resize" and isinstance(h_val, str):
                new_hover = h_val
                role = _RESIZE_ROLE_MAP.get(h_val)
                if role is not None:
                    self.setCursor(_HANDLE_CURSORS[role])
            elif h_kind == "vertex":
                new_hover = f"v{h_val}"
                self.setCursor(Qt.CursorShape.CrossCursor)
            elif h_kind == "rotate":
                new_hover = "rotate"
                self.setCursor(Qt.CursorShape.CrossCursor)
            elif h_kind == "label_rotate":
                new_hover = "label_rotate"
                self.setCursor(Qt.CursorShape.CrossCursor)
            else:
                new_hover = "anchor"
                self.setCursor(Qt.CursorShape.CrossCursor)
        elif self.isSelected() and not self._locked and self._hit_test_label(event.pos()):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.isSelected() and not self._locked:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        if new_hover != self._hovered_handle:
            self._hovered_handle = new_hover
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._hovered_handle is not None:
            self._hovered_handle = None
            self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        was_selected = self.isSelected()
        if not was_selected:
            mods = event.modifiers()
            multi_mod = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            if not (mods & multi_mod):
                scene = self.scene()
                if scene is not None:
                    scene.clearSelection()
            self.setSelected(True)
        if self._locked:
            self._dragging_body = False
            self._dragging_label = False
            self._active_handle = None
            self._active_vertex = None
            self._rotating = False
            self._rotating_label = False
            event.accept()
            return

        self._drag_start_scene = event.scenePos()
        self._initial_spec = self._spec
        self._initial_label_offset = (
            float(self._spec.label_style.offset_x),
            float(self._spec.label_style.offset_y),
        )
        self._initial_label_rotation = float(self._spec.label_style.rotation)
        self._initial_label_center = QPointF(self._label_rect.center())
        self._initial_label_pointer_angle = math.degrees(
            math.atan2(
                event.scenePos().y() - self._initial_label_center.y(),
                event.scenePos().x() - self._initial_label_center.x(),
            )
        )
        self._initial_label_align_angle = (
            _normalize_upright_angle(self._caption_line_angle_deg())
            if self._spec.label_style.align_with_line
            else 0.0
        )
        r = self._box_rect()
        self._initial_points_rect = (
            float(r.x()),
            float(r.y()),
            float(r.width()),
            float(r.height()),
        )
        if self._is_rotatable_box():
            self._initial_center_scene = self._box_center(self._spec)
            self._initial_rotation = float(self._spec.rotation)
        elif (
            self._spec.kind
            in (
                AnnotationKind.LINE,
                AnnotationKind.ARROW,
                AnnotationKind.UNDERLINE,
                AnnotationKind.STRIKETHROUGH,
            )
            and len(self._spec.points) == 2
        ):
            self._initial_center_scene = r.center()
            self._initial_rotation = _measurement_base_angle_deg(self._spec.points)
        else:
            self._initial_center_scene = r.center()
            self._initial_rotation = float(self._spec.rotation)
        self._initial_pointer_angle = math.degrees(
            math.atan2(
                event.scenePos().y() - self._initial_center_scene.y(),
                event.scenePos().x() - self._initial_center_scene.x(),
            )
        )
        self._dirty_during_drag = False
        self._active_handle = None
        self._active_vertex = None
        self._rotating = False
        self._rotating_label = False
        self._dragging_label = False

        hit = self._hit_test_handle(event.pos())
        if hit is not None:
            h_kind, h_val = hit
            if h_kind == "rotate":
                self._rotating = True
                self._dragging_body = False
                event.accept()
                return
            if h_kind == "label_rotate":
                self._rotating_label = True
                self._active_handle = "label_rotate"
                self._dragging_body = False
                event.accept()
                return
            if h_kind == "anchor":
                self._active_handle = "anchor"
                self._dragging_body = False
                event.accept()
                return
            if h_kind == "vertex" and isinstance(h_val, int):
                self._active_vertex = h_val
                self._dragging_body = False
                event.accept()
                return
            if h_kind == "resize" and isinstance(h_val, str):
                self._active_handle = h_val
                self._dragging_body = False
                event.accept()
                return

        if was_selected and self._hit_test_label(event.pos()):
            self._dragging_label = True
            self._dragging_body = False
            self._active_handle = "label"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        self._dragging_body = True
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if (
            not self._dragging_body
            and not self._dragging_label
            and self._active_handle is None
            and self._active_vertex is None
            and not self._rotating
            and not self._rotating_label
        ):
            super().mouseMoveEvent(event)
            return
        sp = event.scenePos()
        s0 = self._initial_spec
        dx = float(sp.x() - self._drag_start_scene.x())
        dy = float(sp.y() - self._drag_start_scene.y())
        mods = event.modifiers()
        ctrl_held = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if self._rotating_label:
            cx = float(self._initial_label_center.x())
            cy = float(self._initial_label_center.y())
            cur_angle = math.degrees(math.atan2(sp.y() - cy, sp.x() - cx))
            raw_delta = cur_angle - self._initial_label_pointer_angle
            init_effective = self._initial_label_align_angle + self._initial_label_rotation
            final_global, applied_delta = compute_rotation_angles(
                init_effective,
                raw_delta,
                shift_held=shift_held,
                ctrl_held=ctrl_held,
                step_deg=10.0,
            )
            if ctrl_held:
                new_rot = _clamp_label_rotation(final_global - self._initial_label_align_angle)
            else:
                new_rot = _clamp_label_rotation(self._initial_label_rotation + applied_delta)
            new_style = replace(s0.label_style, rotation=new_rot)
            self.update_spec(replace(s0, label_style=new_style))
            if self._callbacks.show_hud is not None:
                if ctrl_held:
                    hud = f"{final_global:.1f}° (global)"
                elif shift_held:
                    hud = f"{final_global:.1f}° (Δ {applied_delta:+.0f}°)"
                else:
                    hud = f"{final_global:.1f}°"
                self._callbacks.show_hud(sp, hud)
            self._dirty_during_drag = True
            event.accept()
            return

        if self._dragging_label:
            new_ox = self._initial_label_offset[0] + dx
            new_oy = self._initial_label_offset[1] + dy
            if ctrl_held:
                new_ox = round(new_ox / 5.0) * 5.0
                new_oy = round(new_oy / 5.0) * 5.0
            new_style = replace(
                s0.label_style,
                offset_x=new_ox,
                offset_y=new_oy,
            )
            self.update_spec(replace(s0, label_style=new_style))
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(sp, f"ΔX {new_ox:+.0f}, ΔY {new_oy:+.0f} pt")
            self._dirty_during_drag = True
            event.accept()
            return

        if self._rotating:
            cx = self._initial_center_scene.x()
            cy = self._initial_center_scene.y()
            cur_angle = math.degrees(math.atan2(sp.y() - cy, sp.x() - cx))
            raw_delta = cur_angle - self._initial_pointer_angle
            final_angle, delta_deg = compute_rotation_angles(
                self._initial_rotation,
                raw_delta,
                shift_held=shift_held,
                ctrl_held=ctrl_held,
                step_deg=10.0,
            )
            if self._is_rotatable_box():
                self.update_spec(replace(s0, rotation=final_angle))
            elif len(s0.points) >= 2:
                rot_pts = rotate_points_around_center(s0.points, cx, cy, delta_deg)
                if s0.kind in (AnnotationKind.POLYGON, AnnotationKind.CLOUD):
                    xs = [p.x for p in rot_pts]
                    ys = [p.y for p in rot_pts]
                    bx, by = min(xs), min(ys)
                    bw = max(4.0, max(xs) - bx)
                    bh = max(4.0, max(ys) - by)
                    self.update_spec(
                        replace(
                            s0,
                            points=rot_pts,
                            x=bx,
                            y=by,
                            width=bw,
                            height=bh,
                            rotation=final_angle,
                        )
                    )
                else:
                    self.update_spec(replace(s0, points=rot_pts, rotation=final_angle))
            if self._callbacks.show_hud is not None:
                if ctrl_held:
                    hud = f"{final_angle:.1f}° (global)"
                elif shift_held:
                    hud = f"{final_angle:.1f}° (Δ {delta_deg:+.0f}°)"
                else:
                    hud = f"{final_angle:.1f}°"
                self._callbacks.show_hud(sp, hud)
            self._dirty_during_drag = True
            event.accept()
            return

        if self._active_vertex is not None and len(s0.points) >= 2:
            pts = list(s0.points)
            target = Point2D(float(sp.x()), float(sp.y()))
            if ctrl_held:
                anchor_idx = self._active_vertex - 1 if self._active_vertex > 0 else 1
                target = snap_point_to_angle_step(
                    pts[anchor_idx], target, ctrl_held=True, step_deg=10.0
                )
                if self._callbacks.show_hud is not None:
                    a = pts[anchor_idx]
                    ang = math.degrees(math.atan2(target.y - a.y, target.x - a.x))
                    self._callbacks.show_hud(sp, f"{ang:.0f}°")
            elif shift_held and self._callbacks.get_other_rects is not None:
                others = self._callbacks.get_other_rects("annotation", self._uid, self._group_id)
                target, guides = snap_point_to_rects(
                    target, others, threshold=10.0 * self._inv_zoom()
                )
                if guides:
                    if self._callbacks.show_guides is not None:
                        self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                    if self._callbacks.show_hud is not None:
                        self._callbacks.show_hud(sp, "Snap")
                else:
                    self._clear_feedback()
            else:
                self._clear_feedback()
            pts[self._active_vertex] = target
            self.update_spec(replace(s0, points=tuple(pts)))
            self._dirty_during_drag = True
            event.accept()
            return

        if self._active_handle == "anchor":
            self.update_spec(replace(s0, anchor=Point2D(float(sp.x()), float(sp.y()))))
            self._dirty_during_drag = True
            event.accept()
            return

        if self._active_handle in _RESIZE_ROLE_MAP:
            role = _RESIZE_ROLE_MAP[self._active_handle]
            hud_suffix = ""
            if self._is_rotatable_box():
                dx_local, dy_local = _rotate_vec(dx, dy, -self._initial_rotation)
                snapped_edge = False
                if (
                    shift_held
                    and abs(self._initial_rotation) < 0.5
                    and self._callbacks.get_other_rects is not None
                ):
                    ox0, oy0, ow0, oh0 = compute_resized_local_rect(
                        s0.width, s0.height, role, dx_local, dy_local,
                        keep_aspect=False, min_w=20.0, min_h=14.0,
                    )
                    others = self._callbacks.get_other_rects(
                        "annotation", self._uid, self._group_id
                    )
                    sdx, sdy, guides = snap_resize_edges(
                        QRectF(s0.x + ox0, s0.y + oy0, ow0, oh0),
                        role, others, threshold=10.0 * self._inv_zoom(),
                    )
                    if guides:
                        snapped_edge = True
                        off_x, off_y, new_w, new_h = compute_resized_local_rect(
                            s0.width, s0.height, role, dx_local + sdx, dy_local + sdy,
                            keep_aspect=False, min_w=20.0, min_h=14.0,
                        )
                        if self._callbacks.show_guides is not None:
                            self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                        hud_suffix = " (Snap)"
                    else:
                        self._clear_feedback()
                elif not shift_held:
                    self._clear_feedback()
                if not snapped_edge:
                    off_x, off_y, new_w, new_h = compute_resized_local_rect(
                        s0.width,
                        s0.height,
                        role,
                        dx_local,
                        dy_local,
                        keep_aspect=shift_held,
                        min_w=20.0,
                        min_h=14.0,
                    )
                dcx_local = off_x + (new_w - s0.width) * 0.5
                dcy_local = off_y + (new_h - s0.height) * 0.5
                dcx_scene, dcy_scene = _rotate_vec(dcx_local, dcy_local, self._initial_rotation)
                new_cx = self._initial_center_scene.x() + dcx_scene
                new_cy = self._initial_center_scene.y() + dcy_scene
                x, y, w, h = new_cx - new_w * 0.5, new_cy - new_h * 0.5, new_w, new_h
                if ctrl_held and abs(self._initial_rotation) < 0.5:
                    x, y, w, h = _snap_resize_rect_to_step(
                        x, y, w, h, role, step=DEFAULT_GRID_STEP_PT, min_w=20.0, min_h=14.0
                    )
                    hud_suffix = " (10 pt)"
                self.update_spec(replace(s0, x=x, y=y, width=w, height=h))
            elif len(s0.points) >= 3:
                ox, oy, ow, oh = self._initial_points_rect
                snapped_edge = False
                if shift_held and self._callbacks.get_other_rects is not None:
                    ox0, oy0, ow0, oh0 = compute_resized_local_rect(
                        ow, oh, role, dx, dy, keep_aspect=False, min_w=16.0, min_h=12.0
                    )
                    others = self._callbacks.get_other_rects(
                        "annotation", self._uid, self._group_id
                    )
                    sdx, sdy, guides = snap_resize_edges(
                        QRectF(ox + ox0, oy + oy0, ow0, oh0),
                        role, others, threshold=10.0 * self._inv_zoom(),
                    )
                    if guides:
                        snapped_edge = True
                        off_x, off_y, new_w, new_h = compute_resized_local_rect(
                            ow, oh, role, dx + sdx, dy + sdy,
                            keep_aspect=False, min_w=16.0, min_h=12.0,
                        )
                        if self._callbacks.show_guides is not None:
                            self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                        hud_suffix = " (Snap)"
                    else:
                        self._clear_feedback()
                elif not shift_held:
                    self._clear_feedback()
                if not snapped_edge:
                    off_x, off_y, new_w, new_h = compute_resized_local_rect(
                        ow,
                        oh,
                        role,
                        dx,
                        dy,
                        keep_aspect=shift_held,
                        min_w=16.0,
                        min_h=12.0,
                    )
                x, y, w, h = ox + off_x, oy + off_y, new_w, new_h
                if ctrl_held:
                    x, y, w, h = _snap_resize_rect_to_step(
                        x, y, w, h, role, step=DEFAULT_GRID_STEP_PT, min_w=16.0, min_h=12.0
                    )
                    hud_suffix = " (10 pt)"
                new_rect = (x, y, w, h)
                scaled = scale_points_in_rect(s0.points, (ox, oy, ow, oh), new_rect)
                self.update_spec(replace(s0, points=scaled, x=x, y=y, width=w, height=h))
            else:
                off_x, off_y, new_w, new_h = compute_resized_local_rect(
                    s0.width,
                    s0.height,
                    role,
                    dx,
                    dy,
                    keep_aspect=shift_held,
                    min_w=20.0,
                    min_h=14.0,
                )
                x, y, w, h = s0.x + off_x, s0.y + off_y, new_w, new_h
                if ctrl_held:
                    x, y, w, h = _snap_resize_rect_to_step(
                        x, y, w, h, role, step=DEFAULT_GRID_STEP_PT, min_w=20.0, min_h=14.0
                    )
                    hud_suffix = " (10 pt)"
                self.update_spec(replace(s0, x=x, y=y, width=w, height=h))
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(sp, f"{w:.0f} × {h:.0f} pt{hud_suffix}")
            self._dirty_during_drag = True
            event.accept()
            return

        if ctrl_held:
            mode = (
                self._callbacks.get_grid_mode()
                if self._callbacks.get_grid_mode is not None
                else GridSnapMode.OBJECT
            )
            if self._is_rotatable_box():
                angle_deg = self._initial_rotation
                origin = (s0.x, s0.y)
            elif s0.kind in (AnnotationKind.ARROW, AnnotationKind.LINE) and len(s0.points) == 2:
                angle_deg = _measurement_base_angle_deg(s0.points)
                origin = (s0.points[0].x, s0.points[0].y)
            else:
                angle_deg = 0.0
                origin = (s0.x, s0.y)
            dx, dy = snap_translation_to_grid(
                origin, dx, dy, angle_deg=angle_deg, mode=mode, step=DEFAULT_GRID_STEP_PT
            )
            if self._callbacks.show_guides is not None:
                guide_angle = angle_deg if mode is GridSnapMode.OBJECT else 0.0
                center = QPointF(
                    self._initial_center_scene.x() + dx,
                    self._initial_center_scene.y() + dy,
                )
                self._callbacks.show_guides(
                    _build_grid_guides(center, guide_angle),
                    QColor(25, 118, 210, 130),
                )
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(sp, f"Δ {dx:+.0f}, {dy:+.0f} pt")
        elif shift_held and self._callbacks.get_other_rects is not None:
            others = self._callbacks.get_other_rects("annotation", self._uid, self._group_id)
            cur_rect = self.scene_content_rect()
            if self._is_point_list_kind():
                shift_dx = (s0.points[0].x + dx) - self._spec.points[0].x
                shift_dy = (s0.points[0].y + dy) - self._spec.points[0].y
            else:
                shift_dx = (s0.x + dx) - self._spec.x
                shift_dy = (s0.y + dy) - self._spec.y
            sdx, sdy, guides = snap_rect_to_edges(
                cur_rect.translated(shift_dx, shift_dy),
                others,
                threshold=10.0 * self._inv_zoom(),
            )
            dx += sdx
            dy += sdy
            if guides:
                if self._callbacks.show_guides is not None:
                    self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                if self._callbacks.show_hud is not None:
                    self._callbacks.show_hud(sp, "Snap")
            else:
                self._clear_feedback()
        else:
            self._clear_feedback()

        if self._is_point_list_kind():
            moved = translate_points(s0.points, dx, dy)
            self.update_spec(replace(s0, points=moved))
        else:
            new_anchor = (
                Point2D(s0.anchor.x + dx, s0.anchor.y + dy) if s0.anchor is not None else None
            )
            self.update_spec(replace(s0, x=s0.x + dx, y=s0.y + dy, anchor=new_anchor))
        if self._group_id is not None and self._callbacks.preview_group_delta is not None:
            self._callbacks.preview_group_delta(self._group_id, "annotation", self._uid, dx, dy)
        self._dirty_during_drag = True
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        was_body = self._dragging_body
        was_label = self._dragging_label
        was_active = (
            self._dragging_body
            or self._dragging_label
            or self._active_handle is not None
            or self._active_vertex is not None
            or self._rotating
            or self._rotating_label
        )
        self._dragging_body = False
        self._dragging_label = False
        self._active_handle = None
        self._active_vertex = None
        self._rotating = False
        self._rotating_label = False
        self._clear_feedback()
        if was_label:
            if self.isSelected() and not self._locked and self._hit_test_label(event.pos()):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            elif self.isSelected() and not self._locked:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.unsetCursor()
        if was_body and self._group_id is not None and self._callbacks.clear_group_delta:
            self._callbacks.clear_group_delta(self._group_id)
        if was_active:
            if self._dirty_during_drag:
                self._dirty_during_drag = False
                self.spec_changed.emit(self._uid, self._spec)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        self.edit_requested.emit("annotation", self._uid)
        event.accept()


class TransformableRedactionItem(QGraphicsObject):
    """Interactive hatched preview box for a permanent PDF redaction region."""

    spec_changed = Signal(int, object)
    edit_requested = Signal(str, int)

    def __init__(
        self,
        uid: int,
        spec: RedactionBox,
        parent: QGraphicsObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._uid = uid
        self._spec = spec
        self._view_zoom: float = 1.0
        self._locked: bool = False
        self._group_id: int | None = None
        self._active_handle: str | None = None
        self._hovered_handle: str | None = None
        self._dragging_body: bool = False
        self._drag_start_scene = QPointF()
        self._initial_spec = spec
        self._callbacks = InteractionCallbacks()
        self._dirty_during_drag = False

        self.setFlags(
            QGraphicsObject.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsObject.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(25.0)
        self.setData(0, ("redaction", uid))

    @property
    def uid(self) -> int:
        return self._uid

    @property
    def spec(self) -> RedactionBox:
        return self._spec

    def set_interaction_callbacks(self, callbacks: InteractionCallbacks) -> None:
        self._callbacks = callbacks

    def scene_content_rect(self) -> QRectF:
        return self.mapRectToScene(self._rect())

    def _clear_feedback(self) -> None:
        if self._callbacks.clear_guides is not None:
            self._callbacks.clear_guides()
        if self._callbacks.hide_hud is not None:
            self._callbacks.hide_hud()

    def cancel_active_interaction(self) -> bool:
        if not self._dragging_body and self._active_handle is None:
            return False
        self._dragging_body = False
        self._active_handle = None
        self._dirty_during_drag = False
        self.update_spec(self._initial_spec)
        if self._group_id is not None and self._callbacks.clear_group_delta is not None:
            self._callbacks.clear_group_delta(self._group_id)
        self._clear_feedback()
        with contextlib.suppress(RuntimeError):
            self.ungrabMouse()
        return True

    @property
    def locked(self) -> bool:
        return self._locked

    def set_locked(self, locked: bool) -> None:
        self._locked = bool(locked)
        self.update()

    @property
    def group_id(self) -> int | None:
        return self._group_id

    def set_group_id(self, group_id: int | None) -> None:
        self._group_id = group_id
        self.update()

    def set_view_zoom(self, zoom: float) -> None:
        clamped = max(0.05, float(zoom))
        if abs(clamped - self._view_zoom) < 1e-6:
            return
        self.prepareGeometryChange()
        self._view_zoom = clamped
        self.update()

    def itemChange(  # noqa: N802
        self,
        change: QGraphicsObject.GraphicsItemChange,
        value: object,
    ) -> object:
        if change == QGraphicsObject.GraphicsItemChange.ItemSelectedHasChanged:
            self.prepareGeometryChange()
            self.update()
        return super().itemChange(change, value)

    def update_spec(self, new_spec: RedactionBox) -> None:
        self.prepareGeometryChange()
        self._spec = new_spec
        self.update()

    def _inv_zoom(self) -> float:
        return 1.0 / self._view_zoom

    def _rect(self) -> QRectF:
        s = self._spec
        return QRectF(s.x, s.y, s.width, s.height)

    def _resize_handle_anchors(self) -> dict[str, QPointF]:
        r = self._rect()
        cx, cy = r.center().x(), r.center().y()
        hw, hh = r.width() * 0.5, r.height() * 0.5
        return {
            name: QPointF(cx + nx * hw, cy + ny * hh)
            for name, (nx, ny) in _HANDLE_NORMALS.items()
        }

    def _resize_handles(self) -> dict[str, QPointF]:
        r = self._rect()
        cx, cy = r.center().x(), r.center().y()
        hw, hh = r.width() * 0.5, r.height() * 0.5
        outset = _HANDLE_OUTSET * self._inv_zoom()
        return {
            name: QPointF(cx + nx * (hw + outset), cy + ny * (hh + outset))
            for name, (nx, ny) in _HANDLE_NORMALS.items()
        }

    def _corner_handles(self) -> dict[str, QPointF]:
        all_h = self._resize_handles()
        return {k: all_h[k] for k in ("nw", "ne", "se", "sw")}

    def _hit_test_handle(self, pos: QPointF) -> str | None:
        if not self.isSelected() or self._locked:
            return None
        inv = self._inv_zoom()
        hh = _HANDLE_HIT_HALF * inv
        anchor_hit = (_HANDLE_HALF + 2.0) * inv
        handles = self._resize_handles()
        anchors = self._resize_handle_anchors()
        best_name: str | None = None
        best_dist = float("inf")
        for name, hp in handles.items():
            ap = anchors[name]
            in_hc = abs(pos.x() - hp.x()) <= hh and abs(pos.y() - hp.y()) <= hh
            in_anchor = abs(pos.x() - ap.x()) <= anchor_hit and abs(pos.y() - ap.y()) <= anchor_hit
            if in_hc or in_anchor:
                dist = min(
                    math.hypot(pos.x() - hp.x(), pos.y() - hp.y()),
                    math.hypot(pos.x() - ap.x(), pos.y() - ap.y()),
                )
                if dist < best_dist:
                    best_dist = dist
                    best_name = name
        return best_name

    def boundingRect(self) -> QRectF:  # noqa: N802
        pad = max(12.0, (_HANDLE_OUTSET + _HANDLE_HIT_HALF + 8.0) * self._inv_zoom())
        return self._rect().adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:  # noqa: N802
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRect(self._rect())
        if self.isSelected() and not self._locked:
            inv = self._inv_zoom()
            hh = _HANDLE_HIT_HALF * inv
            anchor_hit = (_HANDLE_HALF + 2.0) * inv
            for hp in self._resize_handles().values():
                path = _unite_rect(path, QRectF(hp.x() - hh, hp.y() - hh, hh * 2.0, hh * 2.0))
            for ap in self._resize_handle_anchors().values():
                path = _unite_rect(
                    path,
                    QRectF(
                        ap.x() - anchor_hit,
                        ap.y() - anchor_hit,
                        anchor_hit * 2.0,
                        anchor_hit * 2.0,
                    ),
                )
        return path

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        _ = (option, widget)
        rect = self._rect()
        border_pen = QPen(QColor(200, 30, 30), 1.6, Qt.PenStyle.DashLine)
        border_pen.setCosmetic(True)
        painter.setPen(border_pen)
        painter.setBrush(QBrush(QColor(20, 20, 20, 140), Qt.BrushStyle.BDiagPattern))
        painter.drawRect(rect)

        label = self._spec.overlay_text or "REDACT"
        painter.setPen(QPen(QColor(255, 255, 255)))
        font = QFont()
        font.setBold(True)
        font.setPointSize(9)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

        if self.isSelected() and not self._locked:
            hh = _HANDLE_HALF * self._inv_zoom()
            accent = QColor(200, 30, 30)
            hover_fill = QColor(254, 226, 226)
            for name, hp in self._resize_handles().items():
                _draw_box_handle(
                    painter,
                    hp,
                    hh,
                    accent=accent,
                    hover_fill=hover_fill,
                    is_hovered=self._hovered_handle == name,
                )

    def hoverMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        name = self._hit_test_handle(event.pos())
        if name is not None:
            role = _RESIZE_ROLE_MAP.get(name)
            if role is not None:
                self.setCursor(_HANDLE_CURSORS[role])
        elif self.isSelected() and not self._locked:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        if name != self._hovered_handle:
            self._hovered_handle = name
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._hovered_handle is not None:
            self._hovered_handle = None
            self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if not self.isSelected():
            mods = event.modifiers()
            multi_mod = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            if not (mods & multi_mod):
                scene = self.scene()
                if scene is not None:
                    scene.clearSelection()
            self.setSelected(True)
        if self._locked:
            self._dragging_body = False
            self._active_handle = None
            event.accept()
            return

        self._drag_start_scene = event.scenePos()
        self._initial_spec = self._spec
        self._dirty_during_drag = False
        self._active_handle = self._hit_test_handle(event.pos())
        if self._active_handle is not None:
            self._dragging_body = False
            event.accept()
            return
        self._dragging_body = True
        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if not self._dragging_body and self._active_handle is None:
            super().mouseMoveEvent(event)
            return
        sp = event.scenePos()
        s0 = self._initial_spec
        dx = float(sp.x() - self._drag_start_scene.x())
        dy = float(sp.y() - self._drag_start_scene.y())
        mods = event.modifiers()
        ctrl_held = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift_held = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if self._active_handle in _RESIZE_ROLE_MAP:
            role = _RESIZE_ROLE_MAP[self._active_handle]
            snapped_edge = False
            hud_suffix = ""
            if shift_held and self._callbacks.get_other_rects is not None:
                ox0, oy0, ow0, oh0 = compute_resized_local_rect(
                    s0.width, s0.height, role, dx, dy, keep_aspect=False, min_w=16.0, min_h=10.0
                )
                others = self._callbacks.get_other_rects("redaction", self._uid, self._group_id)
                sdx, sdy, guides = snap_resize_edges(
                    QRectF(s0.x + ox0, s0.y + oy0, ow0, oh0),
                    role, others, threshold=10.0 * self._inv_zoom(),
                )
                if guides:
                    snapped_edge = True
                    off_x, off_y, w, h = compute_resized_local_rect(
                        s0.width, s0.height, role, dx + sdx, dy + sdy,
                        keep_aspect=False, min_w=16.0, min_h=10.0,
                    )
                    if self._callbacks.show_guides is not None:
                        self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                    hud_suffix = " (Snap)"
                else:
                    self._clear_feedback()
            elif not shift_held:
                self._clear_feedback()
            if not snapped_edge:
                off_x, off_y, w, h = compute_resized_local_rect(
                    s0.width,
                    s0.height,
                    role,
                    dx,
                    dy,
                    keep_aspect=shift_held,
                    min_w=16.0,
                    min_h=10.0,
                )
            x, y = s0.x + off_x, s0.y + off_y
            if ctrl_held:
                x, y, w, h = _snap_resize_rect_to_step(
                    x, y, w, h, role, step=DEFAULT_GRID_STEP_PT, min_w=16.0, min_h=10.0
                )
                hud_suffix = " (10 pt)"
            self.update_spec(replace(s0, x=x, y=y, width=w, height=h))
            if self._callbacks.show_hud is not None:
                self._callbacks.show_hud(sp, f"{w:.0f} × {h:.0f} pt{hud_suffix}")
        else:
            if ctrl_held:
                mode = (
                    self._callbacks.get_grid_mode()
                    if self._callbacks.get_grid_mode is not None
                    else GridSnapMode.OBJECT
                )
                dx, dy = snap_translation_to_grid(
                    (s0.x, s0.y), dx, dy, angle_deg=0.0, mode=mode, step=DEFAULT_GRID_STEP_PT
                )
                if self._callbacks.show_guides is not None:
                    center = QPointF(s0.x + s0.width * 0.5 + dx, s0.y + s0.height * 0.5 + dy)
                    self._callbacks.show_guides(
                        _build_grid_guides(center, 0.0),
                        QColor(25, 118, 210, 130),
                    )
                if self._callbacks.show_hud is not None:
                    self._callbacks.show_hud(sp, f"Δ {dx:+.0f}, {dy:+.0f} pt")
            elif shift_held and self._callbacks.get_other_rects is not None:
                others = self._callbacks.get_other_rects("redaction", self._uid, self._group_id)
                cand_rect = QRectF(s0.x + dx, s0.y + dy, s0.width, s0.height)
                sdx, sdy, guides = snap_rect_to_edges(
                    cand_rect, others, threshold=10.0 * self._inv_zoom()
                )
                dx += sdx
                dy += sdy
                if guides:
                    if self._callbacks.show_guides is not None:
                        self._callbacks.show_guides(guides, QColor(220, 40, 140, 210))
                    if self._callbacks.show_hud is not None:
                        self._callbacks.show_hud(sp, "Snap")
                else:
                    self._clear_feedback()
            else:
                self._clear_feedback()
            self.update_spec(replace(s0, x=s0.x + dx, y=s0.y + dy))
            if self._group_id is not None and self._callbacks.preview_group_delta is not None:
                self._callbacks.preview_group_delta(self._group_id, "redaction", self._uid, dx, dy)
        self._dirty_during_drag = True
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        was_body = self._dragging_body
        was_active = self._dragging_body or self._active_handle is not None
        self._dragging_body = False
        self._active_handle = None
        self._clear_feedback()
        if was_body and self._group_id is not None and self._callbacks.clear_group_delta:
            self._callbacks.clear_group_delta(self._group_id)
        if was_active:
            if self._dirty_during_drag:
                self._dirty_during_drag = False
                self.spec_changed.emit(self._uid, self._spec)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        self.edit_requested.emit("redaction", self._uid)
        event.accept()
