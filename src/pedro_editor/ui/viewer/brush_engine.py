"""High-DPI MS-Paint-inspired freehand brush physics engine for Pedro-Editor."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPolygonF

from pedro_editor.core.measure import Point2D

# 1 UI pixel = 0.25 PDF pt (~0.088 mm) so fine 1-2 px strokes match CAD/PDF content scale.
PAINT_PT_PER_UI_PX = 0.25
MAX_PAINT_PIXELS = 16_000_000.0
MAX_PAINT_SIDE = 5600.0
MIN_PAINT_SCALE = 1.0
MAX_PAINT_SCALE = 4.0
MARKER_ALPHA_FACTOR = 0.55


def compute_paint_scale(page_w: float, page_h: float) -> float:
    """Compute crisp paint-layer pixel scale (px per PDF pt) bounded by memory caps."""
    w = max(1.0, float(page_w))
    h = max(1.0, float(page_h))
    by_area = math.sqrt(MAX_PAINT_PIXELS / (w * h))
    by_side = MAX_PAINT_SIDE / max(w, h)
    return max(MIN_PAINT_SCALE, min(MAX_PAINT_SCALE, by_area, by_side))


def ui_px_to_img_px(width_ui: float, paint_scale: float) -> float:
    """Convert a UI stroke width (in ``px``) to image pixels at ``paint_scale``."""
    return max(0.85, float(width_ui) * PAINT_PT_PER_UI_PX * float(paint_scale))


def _spatial_grain(ix: int, iy: int) -> float:
    """Deterministic [0.0, 1.0] paper-grain value at integer image coordinates."""
    h = ((ix * 73856093) ^ (iy * 19349663) ^ ((ix + iy) * 83492791)) & 0xFFFFFFFF
    h = ((h >> 16) ^ h) * 0x45D9F3B & 0xFFFFFFFF
    h = ((h >> 16) ^ h) & 0xFF
    return h / 255.0


@dataclass
class StrokeState:
    """Mutable per-stroke physical state for velocity, graphite buildup, and bristles."""

    last_time: float
    smoothed_speed: float = 180.0
    smoothed_width: float = 2.0
    smoothed_dir: tuple[float, float] = (1.0, 0.0)
    normal_dir: tuple[float, float] = (0.0, 1.0)
    carry_dist: float = 0.0
    bristle_specs: tuple[tuple[float, float, float, float], ...] = ()
    bristle_tips: list[tuple[float, float]] = field(default_factory=list)
    rng_seed: int = 0
    step_counter: int = 0


def init_stroke_state(
    start_x_img: float,
    start_y_img: float,
    w_img: float,
    mode_name: str,
    *,
    seed: int | None = None,
) -> StrokeState:
    """Initialize a fresh :class:`StrokeState` at the start of a freehand stroke."""
    actual_seed = int(seed) if seed is not None else random.randint(1, 2_000_000_000)
    rng = random.Random(actual_seed)
    bristle_specs: list[tuple[float, float, float, float]] = []
    bristle_tips: list[tuple[float, float]] = []

    if mode_name == "brush":
        count = max(7, min(19, round(w_img * 0.9)))
        for i in range(count):
            frac = (i / max(1, count - 1)) * 2.0 - 1.0
            # Outer bristles are slightly softer (lower stiffness) so they bend/splay on turns.
            stiffness = max(0.32, min(0.88, 0.78 - 0.34 * abs(frac) + rng.uniform(-0.06, 0.06)))
            width_factor = max(0.55, 1.15 - 0.35 * abs(frac) + rng.uniform(-0.1, 0.1))
            alpha_factor = max(0.45, 0.95 - 0.30 * abs(frac) + rng.uniform(-0.08, 0.08))
            bristle_specs.append((frac, stiffness, width_factor, alpha_factor))
            bristle_tips.append((start_x_img, start_y_img))

    return StrokeState(
        last_time=time.perf_counter(),
        smoothed_speed=180.0,
        smoothed_width=max(0.85, w_img),
        smoothed_dir=(1.0, 0.0),
        normal_dir=(0.0, 1.0),
        carry_dist=0.0,
        bristle_specs=tuple(bristle_specs),
        bristle_tips=bristle_tips,
        rng_seed=actual_seed,
    )


def _pen_speed_width_multiplier(speed_pt_per_sec: float) -> float:
    """Map pointer speed (pt/s) to fountain-pen stroke width multiplier."""
    if speed_pt_per_sec <= 35.0:
        return 1.60
    if speed_pt_per_sec <= 180.0:
        t = (speed_pt_per_sec - 35.0) / (180.0 - 35.0)
        return 1.60 - t * (1.60 - 1.00)
    if speed_pt_per_sec <= 650.0:
        t = (speed_pt_per_sec - 180.0) / (650.0 - 180.0)
        return 1.00 - t * (1.00 - 0.30)
    return 0.30


def paint_stroke_segment(
    target_img: QImage,
    stroke_buf: QImage | None,
    p0: Point2D,
    p1: Point2D,
    mode_name: str,
    color_rgb: tuple[float, float, float],
    width_ui: float,
    opacity: float,
    paint_scale: float,
    state: StrokeState,
    *,
    dt: float | None = None,
) -> QRectF:
    """Paint one segment from ``p0`` to ``p1`` (PDF pt coords) and return dirty rect in img px."""
    now = time.perf_counter()
    if dt is not None:
        dt_val = max(0.004, float(dt))
    else:
        elapsed = now - state.last_time
        dt_val = elapsed if 0.004 <= elapsed <= 0.25 else (1.0 / 60.0)
    state.last_time = now

    r = max(0, min(255, round(float(color_rgb[0]) * 255.0)))
    g = max(0, min(255, round(float(color_rgb[1]) * 255.0)))
    b = max(0, min(255, round(float(color_rgb[2]) * 255.0)))
    op = max(0.05, min(1.0, float(opacity)))
    w_img = ui_px_to_img_px(width_ui, paint_scale)

    s = float(paint_scale)
    x0, y0 = float(p0.x) * s, float(p0.y) * s
    x1, y1 = float(p1.x) * s, float(p1.y) * s
    dx_img, dy_img = x1 - x0, y1 - y0
    dist_img = math.hypot(dx_img, dy_img)
    dist_pt = math.hypot(float(p1.x) - float(p0.x), float(p1.y) - float(p0.y))

    margin = max(6.0, w_img * 2.0 + 4.0)
    dirty = QRectF(
        min(x0, x1) - margin,
        min(y0, y1) - margin,
        abs(dx_img) + margin * 2.0,
        abs(dy_img) + margin * 2.0,
    )

    if mode_name == "eraser":
        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            pen = QPen(Qt.GlobalColor.transparent, max(2.0, w_img), Qt.PenStyle.SolidLine)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
        finally:
            painter.end()
        return dirty

    if mode_name == "fineliner":
        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            pen = QPen(
                QColor(r, g, b, round(op * 255.0)),
                w_img,
                Qt.PenStyle.SolidLine,
            )
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
        finally:
            painter.end()
        return dirty

    if mode_name == "pen":
        speed = dist_pt / dt_val
        state.smoothed_speed = 0.30 * speed + 0.70 * state.smoothed_speed
        target_w = max(0.75, w_img * _pen_speed_width_multiplier(state.smoothed_speed))
        prev_w = max(0.75, state.smoothed_width)
        state.smoothed_width = target_w
        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(r, g, b, round(op * 255.0))))
            steps = max(1, math.ceil(dist_img / max(0.75, min(prev_w, target_w) * 0.28)))
            for i in range(steps + 1):
                t = i / steps
                cx = x0 + dx_img * t
                cy = y0 + dy_img * t
                rad = 0.5 * (prev_w + (target_w - prev_w) * t)
                painter.drawEllipse(QPointF(cx, cy), rad, rad)
        finally:
            painter.end()
        return dirty

    if mode_name == "pencil":
        # Consistent graphite width + deterministic grain + progressive buildup on re-passes.
        step = max(0.75, w_img * 0.42)
        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.setPen(Qt.PenStyle.NoPen)
            base_alpha = op * 0.24
            radius = max(0.55, w_img * 0.48)
            grain_r = max(0.6, w_img * 0.32)
            # Always place at least one dab on click (dist_img == 0).
            if dist_img < 1e-3:
                dabs = [0.0]
                state.carry_dist = step
            else:
                dabs = []
                d = state.carry_dist
                while d <= dist_img:
                    dabs.append(d / dist_img)
                    d += step
                state.carry_dist = d - dist_img

            for t in dabs:
                cx = x0 + dx_img * t
                cy = y0 + dy_img * t
                grain = _spatial_grain(int(cx), int(cy))
                # Soft graphite core dab
                a_core = max(1, min(255, round(base_alpha * (0.65 + 0.55 * grain) * 255.0)))
                painter.setBrush(QBrush(QColor(r, g, b, a_core)))
                painter.drawEllipse(QPointF(cx, cy), radius, radius)
                # Subtle offset dry-grain micro-speck
                gx = cx + (grain - 0.5) * w_img * 0.55
                gy = cy + (_spatial_grain(int(cx) + 17, int(cy) + 31) - 0.5) * w_img * 0.55
                a_speck = max(1, min(255, round(base_alpha * (0.45 + 0.65 * grain) * 255.0)))
                painter.setBrush(QBrush(QColor(r, g, b, a_speck)))
                painter.drawRect(QRectF(gx, gy, grain_r, grain_r))
        finally:
            painter.end()
        return dirty

    if mode_name == "marker":
        # 45-degree rigid chisel tip; use stroke buffer when provided to avoid self-darkening.
        half = max(2.0, w_img * 0.5)
        ox, oy = half * 0.70710678, -half * 0.70710678
        poly = QPolygonF(
            [
                QPointF(x0 - ox, y0 - oy),
                QPointF(x0 + ox, y0 + oy),
                QPointF(x1 + ox, y1 + oy),
                QPointF(x1 - ox, y1 - oy),
            ]
        )
        if stroke_buf is not None:
            painter = QPainter(stroke_buf)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            try:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(r, g, b, 255)))
                painter.drawPolygon(poly)
            finally:
                painter.end()
        else:
            painter = QPainter(target_img)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            try:
                painter.setPen(Qt.PenStyle.NoPen)
                marker_alpha = max(1, round(op * MARKER_ALPHA_FACTOR * 255.0))
                painter.setBrush(QBrush(QColor(r, g, b, marker_alpha)))
                painter.drawPolygon(poly)
            finally:
                painter.end()
        return dirty

    if mode_name == "brush":
        if not state.bristle_specs:
            fresh = init_stroke_state(x0, y0, w_img, "brush", seed=state.rng_seed)
            state.bristle_specs = fresh.bristle_specs
            state.bristle_tips = fresh.bristle_tips

        if dist_img > 1e-3:
            ux, uy = dx_img / dist_img, dy_img / dist_img
        else:
            ux, uy = state.smoothed_dir

        prev_ux, prev_uy = state.smoothed_dir
        cross = prev_ux * uy - prev_uy * ux
        dot = max(-1.0, min(1.0, prev_ux * ux + prev_uy * uy))
        turn_rad = math.atan2(cross, dot)

        # Damped direction & normal rotation simulate bristle lag/bending on turns.
        turn_follow = min(0.85, max(0.18, dist_img / max(2.0, w_img * 0.9)))
        new_ux = prev_ux * (1.0 - turn_follow) + ux * turn_follow
        new_uy = prev_uy * (1.0 - turn_follow) + uy * turn_follow
        n_len = max(1e-6, math.hypot(new_ux, new_uy))
        new_ux, new_uy = new_ux / n_len, new_uy / n_len
        state.smoothed_dir = (new_ux, new_uy)

        target_nx, target_ny = -new_uy, new_ux
        nx = state.normal_dir[0] * (1.0 - turn_follow) + target_nx * turn_follow
        ny = state.normal_dir[1] * (1.0 - turn_follow) + target_ny * turn_follow
        norm_len = max(1e-6, math.hypot(nx, ny))
        nx, ny = nx / norm_len, ny / norm_len
        state.normal_dir = (nx, ny)

        abs_turn = abs(turn_rad)
        half = max(1.0, w_img * 0.5)
        n_bristles = len(state.bristle_specs)
        base_bw = max(0.7, (w_img / max(1, n_bristles)) * 1.25)

        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            for idx, (frac, stiffness, width_factor, alpha_factor) in enumerate(
                state.bristle_specs
            ):
                # Outer bristles on the turn splay outward while inner ones compress slightly.
                on_outside = (frac * turn_rad) > 0.0
                if on_outside:
                    splay = 1.0 + min(0.55, abs_turn * 0.65)
                else:
                    splay = max(0.78, 1.0 - abs_turn * 0.25)
                off = frac * half * splay
                target_tx = x1 + nx * off
                target_ty = y1 + ny * off

                prev_tx, prev_ty = state.bristle_tips[idx]
                lag = min(1.0, stiffness * (0.45 + min(0.55, dist_img / max(2.0, w_img * 0.5))))
                new_tx = prev_tx + (target_tx - prev_tx) * lag
                new_ty = prev_ty + (target_ty - prev_ty) * lag
                state.bristle_tips[idx] = (new_tx, new_ty)

                alpha = max(1, min(255, round(op * alpha_factor * 215.0)))
                bpen = QPen(QColor(r, g, b, alpha), max(0.65, base_bw * width_factor))
                bpen.setCapStyle(Qt.PenCapStyle.RoundCap)
                bpen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(bpen)
                painter.drawLine(QPointF(prev_tx, prev_ty), QPointF(new_tx, new_ty))
        finally:
            painter.end()
        return dirty

    if mode_name == "spray":
        rng = random.Random(state.rng_seed + state.step_counter * 7919)
        state.step_counter += 1
        radius = max(2.0, w_img * 0.65)
        sigma = radius * 0.42
        # Dwell time increases spray density even when cursor moves very slowly.
        dwell_boost = min(3.0, max(1.0, dt_val / (1.0 / 60.0)))
        steps = max(1, int(dist_img / max(2.0, sigma * 0.6)))
        dots_per_step = max(4, round(max(1.0, radius * 0.45) * dwell_boost))
        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.setPen(Qt.PenStyle.NoPen)
            for i in range(steps + 1):
                t = i / steps
                cx = x0 + dx_img * t
                cy = y0 + dy_img * t
                for _ in range(dots_per_step):
                    gx = max(-radius, min(radius, rng.gauss(0.0, sigma)))
                    gy = max(-radius, min(radius, rng.gauss(0.0, sigma)))
                    radial = math.hypot(gx, gy) / max(1e-3, radius)
                    if radial > 1.0:
                        continue
                    dot_r = max(0.45, (1.0 - 0.55 * radial) * min(1.8, max(0.65, w_img * 0.08)))
                    dot_a = max(1, min(255, round(op * (1.0 - 0.65 * radial) * 185.0)))
                    painter.setBrush(QBrush(QColor(r, g, b, dot_a)))
                    painter.drawEllipse(QPointF(cx + gx, cy + gy), dot_r, dot_r)
        finally:
            painter.end()
        return dirty

    return dirty
