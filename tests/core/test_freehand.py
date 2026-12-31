"""Unit tests for pure-Python resolution-independent vector freehand strokes."""

from __future__ import annotations

import ast
from pathlib import Path

from pedro_editor.core.freehand import (
    PaintStroke,
    SprayDot,
    StrokeSample,
    erase_strokes_along_segment,
    stroke_bounding_box,
)
from pedro_editor.core.measure import Point2D


def test_freehand_module_has_no_qt_imports() -> None:
    path = Path(__file__).resolve().parents[2] / "src" / "pedro_editor" / "core" / "freehand.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("PySide6")
                assert not alias.name.startswith("Qt")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("PySide6")
            assert not node.module.startswith("Qt")


def test_stroke_bounding_box_and_eraser_splitting() -> None:
    next_id = [10]

    def alloc() -> int:
        next_id[0] += 1
        return next_id[0]

    line = PaintStroke(
        uid=1,
        tool="fineliner",
        color=(0.0, 0.0, 0.0),
        width_pt=1.0,
        opacity=1.0,
        samples=(StrokeSample(10.0, 50.0), StrokeSample(110.0, 50.0)),
    )
    box = stroke_bounding_box(line)
    assert box[0] < 10.0 and box[2] > 110.0

    # Cut straight through the middle -> splits into 2 surviving sub-strokes
    after_cut, modified = erase_strokes_along_segment(
        [line], Point2D(60.0, 30.0), Point2D(60.0, 70.0), radius_pt=8.0, next_uid_fn=alloc
    )
    assert modified is True
    assert len(after_cut) == 2
    assert after_cut[0].samples[-1].x < 55.0
    assert after_cut[1].samples[0].x > 65.0

    # Misses completely -> unchanged
    same, mod_miss = erase_strokes_along_segment(
        after_cut, Point2D(60.0, 200.0), Point2D(60.0, 250.0), radius_pt=5.0, next_uid_fn=alloc
    )
    assert mod_miss is False
    assert len(same) == 2

    # Wide sweep removes both pieces
    wiped, mod_wipe = erase_strokes_along_segment(
        after_cut, Point2D(0.0, 50.0), Point2D(120.0, 50.0), radius_pt=20.0, next_uid_fn=alloc
    )
    assert mod_wipe is True
    assert wiped == []


def test_eraser_removes_only_hit_spray_dots() -> None:
    spray = PaintStroke(
        uid=2,
        tool="spray",
        color=(0.8, 0.1, 0.4),
        width_pt=2.0,
        opacity=0.8,
        dots=(
            SprayDot(20.0, 20.0, 0.5, 0.8),
            SprayDot(21.0, 21.0, 0.5, 0.8),
            SprayDot(80.0, 80.0, 0.5, 0.8),
        ),
    )
    after, changed = erase_strokes_along_segment(
        [spray], Point2D(15.0, 15.0), Point2D(25.0, 25.0), radius_pt=6.0, next_uid_fn=lambda: 99
    )
    assert changed is True
    assert len(after) == 1
    assert len(after[0].dots) == 1
    assert after[0].dots[0].x == 80.0
