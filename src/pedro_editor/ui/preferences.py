"""Persistent application preferences backed by QSettings (with in-memory test fallback)."""

from __future__ import annotations

import json
import os
from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

MAX_RECENT_FILES = 10


class ThemeMode(StrEnum):
    """User-selectable application color theme mode."""

    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class AppPreferences:
    """Typed wrapper around QSettings for theme, language, recents, and layout state."""

    def __init__(self, settings: QSettings | None = None) -> None:
        if settings is not None:
            self._settings: QSettings | None = settings
            self._memory: dict[str, object] | None = None
        elif "PYTEST_CURRENT_TEST" not in os.environ:
            self._settings = QSettings("Pedro-Editor", "Pedro-Editor")
            self._memory = None
        else:
            # Keep headless tests isolated from the Windows registry.
            self._settings = None
            self._memory = {}

    def _get(self, key: str, default: object = None) -> object:
        if self._settings is not None:
            return self._settings.value(key, default)
        assert self._memory is not None
        return self._memory.get(key, default)

    def _set(self, key: str, value: object) -> None:
        if self._settings is not None:
            self._settings.setValue(key, value)
            self._settings.sync()
            return
        assert self._memory is not None
        self._memory[key] = value

    def _get_bytes(self, key: str) -> bytes | None:
        raw = self._get(key, None)
        if raw is None:
            return None
        if isinstance(raw, QByteArray):
            return bytes(raw)
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw)
        return None

    def get_theme_mode(self) -> ThemeMode:
        raw = self._get("ui/theme_mode", ThemeMode.SYSTEM.value)
        if isinstance(raw, ThemeMode):
            return raw
        if isinstance(raw, str):
            try:
                return ThemeMode(raw)
            except ValueError:
                return ThemeMode.SYSTEM
        return ThemeMode.SYSTEM

    def set_theme_mode(self, mode: ThemeMode) -> None:
        self._set("ui/theme_mode", mode.value)

    def get_language(self) -> str:
        raw = self._get("ui/language", "pl")
        return raw if raw in ("pl", "en") else "pl"

    def set_language(self, lang: str) -> None:
        if lang in ("pl", "en"):
            self._set("ui/language", lang)

    def get_recent_files(self) -> list[str]:
        raw = self._get("files/recent", [])
        if isinstance(raw, list):
            return [str(p) for p in raw if isinstance(p, (str, Path)) and str(p).strip()]
        if isinstance(raw, tuple):
            return [str(p) for p in raw if isinstance(p, (str, Path)) and str(p).strip()]
        if isinstance(raw, str) and raw.strip():
            return [raw.strip()]
        return []

    def add_recent_file(self, path: Path | str) -> list[str]:
        resolved = str(Path(path).resolve())
        norm_new = os.path.normcase(resolved)
        updated = [resolved]
        for existing in self.get_recent_files():
            if os.path.normcase(existing) == norm_new:
                continue
            updated.append(existing)
            if len(updated) >= MAX_RECENT_FILES:
                break
        self._set("files/recent", updated)
        return updated

    def clear_recent_files(self) -> None:
        self._set("files/recent", [])

    def get_grid_mode(self) -> str:
        raw = self._get("viewer/grid_mode", "object")
        return raw if raw in ("object", "global") else "object"

    def set_grid_mode(self, mode: str) -> None:
        if mode in ("object", "global"):
            self._set("viewer/grid_mode", mode)

    def get_window_geometry(self) -> bytes | None:
        return self._get_bytes("ui/window_geometry")

    def set_window_geometry(self, data: bytes) -> None:
        self._set("ui/window_geometry", QByteArray(data))

    def get_workspace_state(self) -> bytes | None:
        return self._get_bytes("viewer/workspace_state")

    def set_workspace_state(self, data: bytes) -> None:
        self._set("viewer/workspace_state", QByteArray(data))

    def get_tool_styles(self) -> dict[str, dict[str, object]]:
        raw = self._get("viewer/tool_styles", "")
        if not isinstance(raw, str) or not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def set_tool_styles(self, styles: dict[str, dict[str, object]]) -> None:
        self._set("viewer/tool_styles", json.dumps(styles, ensure_ascii=False))

    def get_recent_colors(self) -> list[str]:
        raw = self._get("viewer/recent_colors", [])
        if isinstance(raw, (list, tuple)):
            return [str(c).upper() for c in raw if isinstance(c, str) and c.startswith("#")]
        if isinstance(raw, str) and raw.strip():
            return [s.strip().upper() for s in raw.split(",") if s.strip().startswith("#")]
        return []

    def add_recent_color(self, hex_color: str) -> list[str]:
        hx = hex_color.strip().upper()
        if not hx.startswith("#"):
            return self.get_recent_colors()
        updated = [hx]
        for existing in self.get_recent_colors():
            if existing != hx:
                updated.append(existing)
            if len(updated) >= 10:
                break
        self._set("viewer/recent_colors", updated)
        return updated
