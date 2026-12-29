"""Offline user-defined vector shape library stored as atomic JSON."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from pedro_editor.core.io_utils import atomic_output_path


@dataclass(frozen=True)
class CustomShapeDefinition:
    """Reusable normalized vector shape stored in ``[0.0, 1.0] x [0.0, 1.0]`` space."""

    name: str
    norm_points: tuple[tuple[float, float], ...]
    closed: bool = True
    default_width_pt: float = 100.0
    default_height_pt: float = 100.0


BUILTIN_CUSTOM_SHAPES: tuple[CustomShapeDefinition, ...] = (
    CustomShapeDefinition(
        name="Star (5)",
        norm_points=(
            (0.5, 0.0),
            (0.618, 0.363),
            (1.0, 0.363),
            (0.691, 0.588),
            (0.809, 0.951),
            (0.5, 0.727),
            (0.191, 0.951),
            (0.309, 0.588),
            (0.0, 0.363),
            (0.382, 0.363),
        ),
        closed=True,
        default_width_pt=90.0,
        default_height_pt=90.0,
    ),
    CustomShapeDefinition(
        name="Arrow Block",
        norm_points=(
            (0.0, 0.3),
            (0.6, 0.3),
            (0.6, 0.05),
            (1.0, 0.5),
            (0.6, 0.95),
            (0.6, 0.7),
            (0.0, 0.7),
        ),
        closed=True,
        default_width_pt=120.0,
        default_height_pt=60.0,
    ),
)


class CustomShapeLibrary:
    """Persistent (or in-memory during pytest) registry of user custom shapes."""

    def __init__(self, storage_path: Path | None = None) -> None:
        if storage_path is not None:
            self._path: Path | None = Path(storage_path)
        elif "PYTEST_CURRENT_TEST" not in os.environ:
            base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
            self._path = base / "Pedro-Editor" / "custom_shapes.json"
        else:
            self._path = None
        self._shapes: dict[str, CustomShapeDefinition] = {}
        self._load()

    def _load(self) -> None:
        self._shapes = {s.name: s for s in BUILTIN_CUSTOM_SHAPES}
        if self._path is None or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name", "")).strip()
            pts_raw = entry.get("norm_points")
            if not name or not isinstance(pts_raw, list) or len(pts_raw) < 2:
                continue
            pts: list[tuple[float, float]] = []
            for p in pts_raw:
                if isinstance(p, (list, tuple)) and len(p) == 2:
                    pts.append((float(p[0]), float(p[1])))
            if len(pts) < 2:
                continue
            self._shapes[name] = CustomShapeDefinition(
                name=name,
                norm_points=tuple(pts),
                closed=bool(entry.get("closed", True)),
                default_width_pt=max(10.0, float(entry.get("default_width_pt", 100.0))),
                default_height_pt=max(10.0, float(entry.get("default_height_pt", 100.0))),
            )

    def _persist(self) -> None:
        if self._path is None:
            return
        builtin_names = {s.name for s in BUILTIN_CUSTOM_SHAPES}
        payload = [
            {
                "name": s.name,
                "norm_points": [[x, y] for x, y in s.norm_points],
                "closed": s.closed,
                "default_width_pt": s.default_width_pt,
                "default_height_pt": s.default_height_pt,
            }
            for s in self._shapes.values()
            if s.name not in builtin_names
        ]
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with atomic_output_path(self._path) as tmp_path:
            tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def list_shapes(self) -> list[CustomShapeDefinition]:
        """Return all built-in and user-defined custom shapes."""
        return list(self._shapes.values())

    def get_shape(self, name: str) -> CustomShapeDefinition | None:
        """Look up a custom shape by name."""
        return self._shapes.get(name)

    def save_shape(self, shape: CustomShapeDefinition) -> None:
        """Add or update a custom shape definition and persist it."""
        clean_name = shape.name.strip()
        if not clean_name:
            raise ValueError("Custom shape name must not be empty.")
        normalized = CustomShapeDefinition(
            name=clean_name,
            norm_points=tuple(shape.norm_points),
            closed=bool(shape.closed),
            default_width_pt=max(10.0, float(shape.default_width_pt)),
            default_height_pt=max(10.0, float(shape.default_height_pt)),
        )
        self._shapes[clean_name] = normalized
        self._persist()

    def delete_shape(self, name: str) -> bool:
        """Delete a user-defined custom shape by name (built-ins are preserved)."""
        builtin_names = {s.name for s in BUILTIN_CUSTOM_SHAPES}
        if name in builtin_names or name not in self._shapes:
            return False
        del self._shapes[name]
        self._persist()
        return True
