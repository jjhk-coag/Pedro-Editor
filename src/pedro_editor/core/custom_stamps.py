"""Offline user-defined stamp library storing raster/SVG assets and atomic JSON index."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pymupdf
from PIL import Image, ImageOps

from pedro_editor.core.exceptions import InvalidInputError, UnsupportedFormatError
from pedro_editor.core.io_utils import atomic_output_path
from pedro_editor.core.stamps import SUPPORTED_STAMP_IMAGE_EXTENSIONS

_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_DEFAULT_MAX_SIDE_PT = 180.0
_MIN_SIDE_PT = 24.0
_MAX_SIDE_PT = 320.0


@dataclass(frozen=True)
class CustomStampDefinition:
    """Reusable custom stamp stored in the local offline library."""

    name: str
    image_path: Path
    default_width_pt: float = 180.0
    default_height_pt: float = 72.0


def _slugify(name: str) -> str:
    slug = _SAFE_SLUG_RE.sub("_", name.strip()).strip("_").lower()
    return slug[:40] or "stamp"


def _compute_default_size_pt(src_w: float, src_h: float) -> tuple[float, float]:
    """Scale source dimensions proportionally so the largest side fits ~180 pt."""
    if src_w <= 0.0 or src_h <= 0.0:
        return (180.0, 72.0)
    largest = max(src_w, src_h)
    scale = _DEFAULT_MAX_SIDE_PT / largest
    w_pt = max(_MIN_SIDE_PT, min(_MAX_SIDE_PT, src_w * scale))
    h_pt = max(_MIN_SIDE_PT, min(_MAX_SIDE_PT, src_h * scale))
    return (round(w_pt, 1), round(h_pt, 1))


def _probe_image_dimensions(path: Path) -> tuple[float, float]:
    """Inspect raster or SVG dimensions without importing Qt."""
    ext = path.suffix.lower()
    if ext == ".svg":
        try:
            with pymupdf.open(str(path)) as svg_doc:
                if svg_doc.page_count == 0:
                    return (180.0, 72.0)
                rect = svg_doc[0].rect
                return (float(rect.width), float(rect.height))
        except (pymupdf.FileDataError, RuntimeError, ValueError, OSError):
            return (180.0, 72.0)
    try:
        with Image.open(path) as img:
            transposed = ImageOps.exif_transpose(img)
            return (float(transposed.width), float(transposed.height))
    except (OSError, ValueError):
        return (180.0, 72.0)


class CustomStampLibrary:
    """Persistent (or isolated temp-dir during pytest) library of user custom stamps."""

    def __init__(self, storage_dir: Path | None = None) -> None:
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        if storage_dir is not None:
            self._dir = Path(storage_dir)
        elif "PYTEST_CURRENT_TEST" not in os.environ:
            base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
            self._dir = base / "Pedro-Editor" / "custom_stamps"
        else:
            self._temp_dir = tempfile.TemporaryDirectory(prefix="pedro_custom_stamps_")
            self._dir = Path(self._temp_dir.name)
        self._assets_dir = self._dir / "assets"
        self._index_path = self._dir / "index.json"
        self._stamps: dict[str, CustomStampDefinition] = {}
        self._load()

    def cleanup(self) -> None:
        """Clean up any pytest-scoped temporary directory owned by this library."""
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def _load(self) -> None:
        self._stamps.clear()
        if not self._index_path.is_file():
            return
        try:
            raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name", "")).strip()
            rel_or_abs = str(entry.get("image_path", "")).strip()
            if not name or not rel_or_abs:
                continue
            candidate = Path(rel_or_abs)
            if not candidate.is_absolute():
                candidate = self._dir / candidate
            if not candidate.is_file():
                continue
            self._stamps[name] = CustomStampDefinition(
                name=name,
                image_path=candidate.resolve(),
                default_width_pt=max(16.0, float(entry.get("default_width_pt", 180.0))),
                default_height_pt=max(12.0, float(entry.get("default_height_pt", 72.0))),
            )

    def _persist(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload: list[dict[str, object]] = []
        for s in self._stamps.values():
            try:
                stored_path = str(s.image_path.resolve().relative_to(self._dir.resolve()))
            except ValueError:
                stored_path = str(s.image_path.resolve())
            payload.append(
                {
                    "name": s.name,
                    "image_path": stored_path,
                    "default_width_pt": s.default_width_pt,
                    "default_height_pt": s.default_height_pt,
                }
            )
        with atomic_output_path(self._index_path) as tmp_path:
            tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def list_stamps(self) -> list[CustomStampDefinition]:
        """Return all saved custom stamps in insertion order."""
        return list(self._stamps.values())

    def get_stamp(self, name: str) -> CustomStampDefinition | None:
        """Look up a saved custom stamp by exact name."""
        return self._stamps.get(name)

    def save_stamp_from_file(
        self,
        name: str,
        source_path: Path,
        *,
        default_width_pt: float | None = None,
        default_height_pt: float | None = None,
    ) -> CustomStampDefinition:
        """Copy a local image/SVG file into the library and persist it."""
        clean_name = name.strip()
        if not clean_name:
            raise InvalidInputError("Custom stamp name must not be empty.")
        src = Path(source_path)
        if not src.is_file():
            raise InvalidInputError(f"Stamp image file not found: {src}")
        ext = src.suffix.lower()
        if ext not in SUPPORTED_STAMP_IMAGE_EXTENSIONS:
            raise UnsupportedFormatError(
                f"Unsupported stamp image extension {ext!r}. "
                f"Supported: {sorted(SUPPORTED_STAMP_IMAGE_EXTENSIONS)}"
            )
        self._assets_dir.mkdir(parents=True, exist_ok=True)
        dest = self._assets_dir / f"{_slugify(clean_name)}_{uuid4().hex[:8]}{ext}"
        shutil.copy2(src, dest)

        if default_width_pt is None or default_height_pt is None:
            raw_w, raw_h = _probe_image_dimensions(dest)
            auto_w, auto_h = _compute_default_size_pt(raw_w, raw_h)
            w_pt = float(default_width_pt) if default_width_pt is not None else auto_w
            h_pt = float(default_height_pt) if default_height_pt is not None else auto_h
        else:
            w_pt = float(default_width_pt)
            h_pt = float(default_height_pt)

        old = self._stamps.get(clean_name)
        definition = CustomStampDefinition(
            name=clean_name,
            image_path=dest.resolve(),
            default_width_pt=max(16.0, w_pt),
            default_height_pt=max(12.0, h_pt),
        )
        self._stamps[clean_name] = definition
        self._persist()
        if old is not None and old.image_path != definition.image_path:
            self._unlink_if_owned(old.image_path)
        return definition

    def save_stamp_from_png_bytes(
        self,
        name: str,
        png_bytes: bytes,
        *,
        default_width_pt: float,
        default_height_pt: float,
    ) -> CustomStampDefinition:
        """Persist raw PNG bytes (e.g. rendered from selected canvas items) as a stamp."""
        clean_name = name.strip()
        if not clean_name:
            raise InvalidInputError("Custom stamp name must not be empty.")
        if not png_bytes:
            raise InvalidInputError("Stamp PNG bytes must not be empty.")
        self._assets_dir.mkdir(parents=True, exist_ok=True)
        dest = self._assets_dir / f"{_slugify(clean_name)}_{uuid4().hex[:8]}.png"
        dest.write_bytes(png_bytes)

        old = self._stamps.get(clean_name)
        definition = CustomStampDefinition(
            name=clean_name,
            image_path=dest.resolve(),
            default_width_pt=max(16.0, float(default_width_pt)),
            default_height_pt=max(12.0, float(default_height_pt)),
        )
        self._stamps[clean_name] = definition
        self._persist()
        if old is not None and old.image_path != definition.image_path:
            self._unlink_if_owned(old.image_path)
        return definition

    def rename_stamp(self, old_name: str, new_name: str) -> CustomStampDefinition:
        """Rename an existing custom stamp definition without touching its asset file."""
        clean_old = old_name.strip()
        clean_new = new_name.strip()
        if not clean_new:
            raise InvalidInputError("Custom stamp name must not be empty.")
        existing = self._stamps.get(clean_old)
        if existing is None:
            raise InvalidInputError(f"Custom stamp not found: {clean_old!r}")
        if clean_new != clean_old and clean_new in self._stamps:
            raise InvalidInputError(f"Custom stamp already exists: {clean_new!r}")
        updated = CustomStampDefinition(
            name=clean_new,
            image_path=existing.image_path,
            default_width_pt=existing.default_width_pt,
            default_height_pt=existing.default_height_pt,
        )
        new_map: dict[str, CustomStampDefinition] = {}
        for k, v in self._stamps.items():
            if k == clean_old:
                new_map[clean_new] = updated
            else:
                new_map[k] = v
        self._stamps = new_map
        self._persist()
        return updated

    def update_stamp_size(
        self, name: str, width_pt: float, height_pt: float
    ) -> CustomStampDefinition:
        """Update the default placement dimensions for an existing custom stamp."""
        clean_name = name.strip()
        existing = self._stamps.get(clean_name)
        if existing is None:
            raise InvalidInputError(f"Custom stamp not found: {clean_name!r}")
        updated = CustomStampDefinition(
            name=existing.name,
            image_path=existing.image_path,
            default_width_pt=max(16.0, float(width_pt)),
            default_height_pt=max(12.0, float(height_pt)),
        )
        self._stamps[clean_name] = updated
        self._persist()
        return updated

    def delete_stamp(self, name: str) -> bool:
        """Delete a saved custom stamp and remove its owned asset file."""
        removed = self._stamps.pop(name, None)
        if removed is None:
            return False
        self._persist()
        self._unlink_if_owned(removed.image_path)
        return True

    def _unlink_if_owned(self, path: Path) -> None:
        try:
            if self._assets_dir.resolve() in path.resolve().parents and path.is_file():
                path.unlink(missing_ok=True)
        except OSError:
            return
