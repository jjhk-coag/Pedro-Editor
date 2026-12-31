"""Pure-Python resolution-independent vector freehand stroke model (zero Qt imports)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pedro_editor.core.measure import Point2D


@dataclass(frozen=True)
class StrokeSample:
    """One sampled point along a freehand vector stroke in PDF point coordinates."""

    x: float
    y: float
    t: float = 0.0
    speed: float = 180.0


@dataclass(frozen=True)
class SprayDot:
    """One airbrush droplet stored in PDF point coordinates."""

    x: float
    y: float
    r: float
    alpha: float


@dataclass(frozen=True)
class PaintStroke:
    """Immutable resolution-independent freehand stroke drawn in PDF point space."""

    uid: int
    tool: str
    color: tuple[float, float, float]
    width_pt: float
    opacity: float
    samples: tuple[StrokeSample, ...] = ()
    dots: tuple[SprayDot, ...] = ()
    seed: int = 1


def stroke_bounding_box(stroke: PaintStroke) -> tuple[float, float, float, float]:
    """Return ``(x0, y0, x1, y1)`` bounding box padded for stroke width and bristles."""
    pad = max(2.0, stroke.width_pt * 2.0)
    if stroke.tool == "spray" and stroke.dots:
        xs = [d.x for d in stroke.dots]
        ys = [d.y for d in stroke.dots]
        max_r = max((d.r for d in stroke.dots), default=0.5)
        return (
            min(xs) - max_r - 1.0,
            min(ys) - max_r - 1.0,
            max(xs) + max_r + 1.0,
            max(ys) + max_r + 1.0,
        )
    if stroke.samples:
        xs = [s.x for s in stroke.samples]
        ys = [s.y for s in stroke.samples]
        return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
    return (0.0, 0.0, 0.0, 0.0)


def _point_to_segment_dist(
    px: float,
    py: float,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> float:
    dx = x1 - x0
    dy = y1 - y0
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-12:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / len_sq))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def _aabb_intersects(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _subdivide_samples(
    samples: tuple[StrokeSample, ...],
    max_step: float,
) -> list[StrokeSample]:
    if len(samples) < 2:
        return list(samples)
    out: list[StrokeSample] = [samples[0]]
    for i in range(len(samples) - 1):
        s0 = samples[i]
        s1 = samples[i + 1]
        dist = math.hypot(s1.x - s0.x, s1.y - s0.y)
        if dist > max_step:
            steps = max(2, math.ceil(dist / max_step))
            for k in range(1, steps + 1):
                t = k / steps
                out.append(
                    StrokeSample(
                        x=s0.x + (s1.x - s0.x) * t,
                        y=s0.y + (s1.y - s0.y) * t,
                        t=s0.t + (s1.t - s0.t) * t,
                        speed=s0.speed + (s1.speed - s0.speed) * t,
                    )
                )
        else:
            out.append(s1)
    return out


def erase_strokes_along_segment(
    strokes: Sequence[PaintStroke],
    p0: Point2D,
    p1: Point2D,
    radius_pt: float,
    *,
    next_uid_fn: Callable[[], int],
) -> tuple[list[PaintStroke], bool]:
    """Erase or split vector strokes intersecting the eraser capsule ``p0 -> p1``.

    Returns ``(updated_strokes, modified)``.
    """
    r_eff = max(0.2, float(radius_pt))
    seg_box = (
        min(p0.x, p1.x) - r_eff - 2.0,
        min(p0.y, p1.y) - r_eff - 2.0,
        max(p0.x, p1.x) + r_eff + 2.0,
        max(p0.y, p1.y) + r_eff + 2.0,
    )
    updated: list[PaintStroke] = []
    modified = False

    for stroke in strokes:
        sbox = stroke_bounding_box(stroke)
        if not _aabb_intersects(sbox, seg_box):
            updated.append(stroke)
            continue

        if stroke.tool == "spray" and stroke.dots:
            kept_dots = tuple(
                d
                for d in stroke.dots
                if _point_to_segment_dist(d.x, d.y, p0.x, p0.y, p1.x, p1.y)
                > r_eff + d.r * 0.5
            )
            if len(kept_dots) == len(stroke.dots):
                updated.append(stroke)
            else:
                modified = True
                if kept_dots:
                    updated.append(
                        PaintStroke(
                            uid=stroke.uid,
                            tool=stroke.tool,
                            color=stroke.color,
                            width_pt=stroke.width_pt,
                            opacity=stroke.opacity,
                            dots=kept_dots,
                            seed=stroke.seed,
                        )
                    )
            continue

        if not stroke.samples:
            continue

        hit_thresh = r_eff + stroke.width_pt * 0.35
        # Single-point dot stroke
        if len(stroke.samples) == 1:
            pt = stroke.samples[0]
            if _point_to_segment_dist(pt.x, pt.y, p0.x, p0.y, p1.x, p1.y) <= hit_thresh:
                modified = True
            else:
                updated.append(stroke)
            continue

        dense = _subdivide_samples(stroke.samples, max_step=max(0.5, r_eff * 0.4))
        runs: list[list[StrokeSample]] = []
        current: list[StrokeSample] = []
        any_erased = False
        for smp in dense:
            if _point_to_segment_dist(smp.x, smp.y, p0.x, p0.y, p1.x, p1.y) <= hit_thresh:
                any_erased = True
                if len(current) >= 2:
                    runs.append(current)
                current = []
            else:
                current.append(smp)
        if len(current) >= 2:
            runs.append(current)

        if not any_erased:
            updated.append(stroke)
            continue

        modified = True
        for idx, run in enumerate(runs):
            uid = stroke.uid if idx == 0 else next_uid_fn()
            updated.append(
                PaintStroke(
                    uid=uid,
                    tool=stroke.tool,
                    color=stroke.color,
                    width_pt=stroke.width_pt,
                    opacity=stroke.opacity,
                    samples=tuple(run),
                    seed=stroke.seed,
                )
            )

    return (updated, modified)
