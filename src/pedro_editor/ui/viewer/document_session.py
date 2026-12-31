"""In-memory non-destructive PDF editing session for the Pedro-Editor viewer."""

from __future__ import annotations

import math
import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

import pymupdf

from pedro_editor.core.annotations import AnnotationSpec, apply_annotations
from pedro_editor.core.bookmarks import BookmarkEntry, normalize_toc_levels
from pedro_editor.core.exceptions import InvalidInputError
from pedro_editor.core.flatten import FlattenConfig, FlattenMode, flatten_pdf
from pedro_editor.core.freehand import PaintStroke
from pedro_editor.core.io_utils import ensure_safe_output_path, open_pdf
from pedro_editor.core.measure import (
    MM_PER_PDF_POINT,
    MeasurementSpec,
    MeasureUnit,
    ScaleCalibration,
    apply_measurements,
)
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus
from pedro_editor.core.native_objects import NativeObjectEdit, apply_native_object_edits
from pedro_editor.core.pages import create_blank_pdf
from pedro_editor.core.redaction import RedactionBox, RedactionConfig, apply_redactions
from pedro_editor.core.stamps import StampSpec, apply_stamps

_SCALE_MM_KEY = "pedro_scale_mm_per_pt"
_SCALE_LABEL_KEY = "pedro_scale_label"
_SCALE_MM_RE = re.compile(rf"{_SCALE_MM_KEY}=([^;\r\n]+)")
_SCALE_LABEL_RE = re.compile(rf"{_SCALE_LABEL_KEY}=([^;\r\n]*)")


def _parse_scale_from_keywords(keywords: str | None) -> ScaleCalibration | None:
    """Parse a persisted :class:`ScaleCalibration` token from PDF ``keywords`` metadata."""
    if not keywords:
        return None
    mm_match = _SCALE_MM_RE.search(keywords)
    if mm_match is None:
        return None
    try:
        mm_per_pt = float(mm_match.group(1).strip())
    except ValueError:
        return None
    if not math.isfinite(mm_per_pt) or mm_per_pt <= 0.0:
        return None

    label_match = _SCALE_LABEL_RE.search(keywords)
    label = label_match.group(1).strip() if label_match is not None else ""
    if not label:
        label = "Custom"
    scale_ratio = mm_per_pt / MM_PER_PDF_POINT
    return ScaleCalibration(mm_per_point=mm_per_pt, label=label, scale_ratio=scale_ratio)


def _merge_scale_into_keywords(existing: str | None, calibration: ScaleCalibration) -> str:
    """Replace any previous ``pedro_scale_*`` tokens in ``existing`` keywords cleanly."""
    kept: list[str] = []
    if existing:
        for raw_part in existing.split(";"):
            part = raw_part.strip()
            if not part:
                continue
            if part.startswith(f"{_SCALE_MM_KEY}=") or part.startswith(f"{_SCALE_LABEL_KEY}="):
                continue
            kept.append(part)
    kept.append(f"{_SCALE_MM_KEY}={calibration.mm_per_point!r}")
    kept.append(f"{_SCALE_LABEL_KEY}={calibration.label}")
    return ";".join(kept)


@dataclass
class PageEntry:
    """Logical page entry tracking original source index and in-memory rotation."""

    uid: int
    source_index: int
    rotation_delta: int = 0
    base_rotation: int = 0

    def __post_init__(self) -> None:
        self.rotation_delta = self.rotation_delta % 360
        self.base_rotation = self.base_rotation % 360

    @property
    def effective_rotation(self) -> int:
        """Total normalized rotation in degrees (``0``, ``90``, ``180``, or ``270``)."""
        return (self.base_rotation + self.rotation_delta) % 360


@dataclass
class SessionMeasurement:
    """In-memory measurement bound to a stable ``page_uid``."""

    uid: int
    page_uid: int
    spec: MeasurementSpec
    uses_default_scale: bool = True
    z_order: int = 0
    locked: bool = False
    group_id: int | None = None


@dataclass
class SessionStamp:
    """In-memory stamp bound to a stable ``page_uid``."""

    uid: int
    page_uid: int
    spec: StampSpec
    z_order: int = 0
    locked: bool = False
    group_id: int | None = None


@dataclass
class SessionAnnotation:
    """In-memory annotation bound to a stable ``page_uid``."""

    uid: int
    page_uid: int
    spec: AnnotationSpec
    z_order: int = 0
    locked: bool = False
    group_id: int | None = None


@dataclass
class SessionRedaction:
    """In-memory redaction box bound to a stable ``page_uid``."""

    uid: int
    page_uid: int
    spec: RedactionBox
    z_order: int = 0
    locked: bool = False
    group_id: int | None = None


@dataclass(frozen=True)
class FlattenedOverlay:
    """Single overlay baked into the PDF content stream on save (non-interactive on canvas)."""

    uid: int
    page_uid: int
    kind: str  # "measurement" | "stamp" | "annotation"
    spec: MeasurementSpec | StampSpec | AnnotationSpec


@dataclass(frozen=True)
class SessionSnapshot:
    """Immutable copy of mutable session state used by ``QUndoStack``."""

    pages: tuple[PageEntry, ...]
    measurements: tuple[SessionMeasurement, ...]
    stamps: tuple[SessionStamp, ...]
    annotations: tuple[SessionAnnotation, ...]
    redactions: tuple[SessionRedaction, ...]
    bookmarks: tuple[BookmarkEntry, ...]
    default_calibration: ScaleCalibration
    unit: MeasureUnit
    next_uid: int
    next_z_order: int
    next_group_id: int
    is_dirty: bool
    paint_layers: tuple[tuple[int, bytes], ...] = ()
    paint_strokes: tuple[tuple[int, tuple[PaintStroke, ...]], ...] = ()
    flattened_overlays: tuple[FlattenedOverlay, ...] = ()
    native_edits: tuple[tuple[str, NativeObjectEdit], ...] = ()


class DocumentSession:
    """Manages an in-memory editing session over a PDF without modifying the file on disk."""

    def __init__(self) -> None:
        self._doc: pymupdf.Document | None = None
        self._path: Path | None = None
        self._password: str | None = None
        self._pages: list[PageEntry] = []
        self._measurements: dict[int, SessionMeasurement] = {}
        self._stamps: dict[int, SessionStamp] = {}
        self._annotations: dict[int, SessionAnnotation] = {}
        self._redactions: dict[int, SessionRedaction] = {}
        self._bookmarks: list[BookmarkEntry] = []
        self._paint_layers: dict[int, bytes] = {}
        self._paint_strokes: dict[int, list[PaintStroke]] = {}
        self._flattened_overlays: list[FlattenedOverlay] = []
        self._native_edits: dict[str, NativeObjectEdit] = {}
        self._is_untitled_blank: bool = False
        self._next_uid: int = 1
        self._next_z_order: int = 1
        self._next_group_id: int = 1
        self._is_dirty: bool = False
        self._revision: int = 0
        self._default_calibration: ScaleCalibration = ScaleCalibration.from_ratio(1.0)
        self._unit: MeasureUnit = MeasureUnit.M
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None

    def _alloc_uid(self) -> int:
        uid = self._next_uid
        self._next_uid += 1
        return uid

    def _alloc_z_order(self) -> int:
        z = self._next_z_order
        self._next_z_order += 1
        return z

    def _alloc_group_id(self) -> int:
        gid = self._next_group_id
        self._next_group_id += 1
        return gid

    def _bump(self, *, dirty: bool = True) -> None:
        if dirty:
            self._is_dirty = True
        self._revision += 1

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def doc(self) -> pymupdf.Document | None:
        """Currently open PyMuPDF document, if any."""
        return self._doc

    @property
    def path(self) -> Path | None:
        """Resolved path of the open source PDF, if any."""
        return self._path

    @property
    def page_count(self) -> int:
        """Number of logical pages currently in the session."""
        return len(self._pages)

    @property
    def is_dirty(self) -> bool:
        """Whether there are unsaved in-memory edits."""
        return self._is_dirty

    @property
    def revision(self) -> int:
        """Monotonically increasing revision counter incremented on mutations."""
        return self._revision

    @property
    def default_calibration(self) -> ScaleCalibration:
        """Current default file-level scale calibration."""
        return self._default_calibration

    @property
    def unit(self) -> MeasureUnit:
        """Active display unit for measurements."""
        return self._unit

    @property
    def is_untitled_blank(self) -> bool:
        """Whether this session started from a newly created temporary blank PDF."""
        return self._is_untitled_blank

    @property
    def pages(self) -> tuple[PageEntry, ...]:
        """Immutable snapshot of logical page entries in display order."""
        return tuple(self._pages)

    @property
    def bookmarks(self) -> tuple[BookmarkEntry, ...]:
        """Immutable snapshot of session bookmarks (TOC)."""
        return tuple(self._bookmarks)

    # ------------------------------------------------------------------
    # Lifecycle & clipboard storage
    # ------------------------------------------------------------------

    def open(self, path: Path, *, password: str | None = None) -> None:
        """Open a PDF document into a fresh non-destructive session."""
        self.close()
        doc = open_pdf(path, password=password)
        self._doc = doc
        self._path = path.resolve()
        self._password = password
        self._pages = [
            PageEntry(
                uid=self._alloc_uid(),
                source_index=i,
                base_rotation=int(doc[i].rotation),
            )
            for i in range(doc.page_count)
        ]

        toc = doc.get_toc(simple=True) or []
        self._bookmarks = [
            BookmarkEntry(
                level=max(1, int(row[0])),
                title=str(row[1]).strip() or f"Page {int(row[2])}",
                page_number=max(1, int(row[2])),
            )
            for row in toc
            if len(row) >= 3
        ]

        keywords = ""
        if doc.metadata:
            keywords = doc.metadata.get("keywords", "") or ""
        parsed_scale = _parse_scale_from_keywords(keywords)
        self._default_calibration = (
            parsed_scale if parsed_scale is not None else ScaleCalibration.from_ratio(1.0)
        )
        self._is_dirty = False
        self._revision += 1

    def close(self) -> None:
        """Close the open document handle cleanly and clear session state."""
        if self._doc is not None:
            try:
                self._doc.close()
            finally:
                self._doc = None
        if self._temp_dir is not None:
            try:
                self._temp_dir.cleanup()
            finally:
                self._temp_dir = None
        self._path = None
        self._password = None
        self._pages.clear()
        self._measurements.clear()
        self._stamps.clear()
        self._annotations.clear()
        self._redactions.clear()
        self._bookmarks.clear()
        self._paint_layers.clear()
        self._paint_strokes.clear()
        self._flattened_overlays.clear()
        self._native_edits.clear()
        self._is_untitled_blank = False
        self._is_dirty = False
        self._default_calibration = ScaleCalibration.from_ratio(1.0)
        self._revision += 1

    def open_new_blank(
        self,
        *,
        width_pt: float = 595.28,
        height_pt: float = 841.89,
        page_count: int = 1,
        title: str = "New document",
    ) -> Path:
        """Create a temporary blank PDF and open it in a fresh non-destructive session."""
        self.close()
        self._temp_dir = tempfile.TemporaryDirectory(prefix="pedro_blank_")
        blank_path = Path(self._temp_dir.name) / f"{title.replace(' ', '_')}_{uuid4().hex[:6]}.pdf"
        create_blank_pdf(
            blank_path,
            width_pt=width_pt,
            height_pt=height_pt,
            page_count=page_count,
            allow_overwrite=True,
        )
        # Keep the temp dir across open() by preserving reference manually.
        saved_temp = self._temp_dir
        self._temp_dir = None
        self.open(blank_path)
        self._temp_dir = saved_temp
        self._is_untitled_blank = True
        self._is_dirty = False
        self._revision += 1
        return blank_path

    def store_clipboard_image(self, png_bytes: bytes) -> Path:
        """Persist pasted clipboard image bytes in a session-scoped temporary directory."""
        if self._temp_dir is None:
            self._temp_dir = tempfile.TemporaryDirectory(prefix="pedro_clip_")
        img_path = Path(self._temp_dir.name) / f"clip_{uuid4().hex[:10]}.png"
        img_path.write_bytes(png_bytes)
        return img_path

    def set_unit(self, unit: MeasureUnit) -> None:
        """Update the active display unit."""
        self._unit = unit
        self._revision += 1

    def set_bookmarks(self, bookmarks: Sequence[BookmarkEntry]) -> None:
        """Replace the in-memory bookmarks list."""
        self._bookmarks = list(bookmarks)
        self._bump(dirty=True)

    def get_paint_layer(self, page_uid: int) -> bytes | None:
        """Return lossless PNG bytes of the erasable freehand paint layer for ``page_uid``."""
        return self._paint_layers.get(page_uid)

    def set_paint_layer(self, page_uid: int, png_bytes: bytes | None) -> None:
        """Store or clear the erasable freehand paint layer PNG bytes for ``page_uid``."""
        if not png_bytes:
            if page_uid in self._paint_layers:
                del self._paint_layers[page_uid]
                self._bump(dirty=True)
            return
        self._paint_layers[page_uid] = bytes(png_bytes)
        self._bump(dirty=True)

    def get_paint_strokes(self, page_uid: int) -> tuple[PaintStroke, ...]:
        """Return resolution-independent vector freehand strokes for ``page_uid``."""
        return tuple(self._paint_strokes.get(page_uid, ()))

    def set_paint_strokes(
        self,
        page_uid: int,
        strokes: Sequence[PaintStroke],
        rendered_png: bytes | None = None,
    ) -> None:
        """Store vector freehand strokes (and optional rendered PNG cache) for ``page_uid``."""
        if strokes:
            self._paint_strokes[page_uid] = list(strokes)
        else:
            self._paint_strokes.pop(page_uid, None)
        if rendered_png:
            self._paint_layers[page_uid] = bytes(rendered_png)
        elif not strokes:
            self._paint_layers.pop(page_uid, None)
        self._bump(dirty=True)

    # ------------------------------------------------------------------
    # Undo / Redo snapshots
    # ------------------------------------------------------------------

    def capture_snapshot(self) -> SessionSnapshot:
        """Capture an isolated copy of mutable session state for Undo/Redo."""
        return SessionSnapshot(
            pages=tuple(replace(p) for p in self._pages),
            measurements=tuple(replace(m) for m in self._measurements.values()),
            stamps=tuple(replace(s) for s in self._stamps.values()),
            annotations=tuple(replace(a) for a in self._annotations.values()),
            redactions=tuple(replace(r) for r in self._redactions.values()),
            bookmarks=tuple(self._bookmarks),
            default_calibration=self._default_calibration,
            unit=self._unit,
            next_uid=self._next_uid,
            next_z_order=self._next_z_order,
            next_group_id=self._next_group_id,
            is_dirty=self._is_dirty,
            paint_layers=tuple(self._paint_layers.items()),
            paint_strokes=tuple(
                (uid, tuple(items)) for uid, items in self._paint_strokes.items()
            ),
            flattened_overlays=tuple(self._flattened_overlays),
            native_edits=tuple(self._native_edits.items()),
        )

    def restore_snapshot(self, snapshot: SessionSnapshot) -> None:
        """Restore session state from ``snapshot`` while keeping the open PDF handle intact."""
        self._pages = [replace(p) for p in snapshot.pages]
        self._measurements = {m.uid: replace(m) for m in snapshot.measurements}
        self._stamps = {s.uid: replace(s) for s in snapshot.stamps}
        self._annotations = {a.uid: replace(a) for a in snapshot.annotations}
        self._redactions = {r.uid: replace(r) for r in snapshot.redactions}
        self._bookmarks = list(snapshot.bookmarks)
        self._paint_layers = {int(uid): bytes(data) for uid, data in snapshot.paint_layers}
        self._paint_strokes = {
            int(uid): list(items) for uid, items in snapshot.paint_strokes
        }
        self._flattened_overlays = list(snapshot.flattened_overlays)
        self._native_edits = dict(snapshot.native_edits)
        self._default_calibration = snapshot.default_calibration
        self._unit = snapshot.unit
        self._next_uid = snapshot.next_uid
        self._next_z_order = snapshot.next_z_order
        self._next_group_id = snapshot.next_group_id
        self._is_dirty = snapshot.is_dirty
        self._revision += 1

    # ------------------------------------------------------------------
    # Page access & lookup
    # ------------------------------------------------------------------

    def get_pymupdf_page(self, display_index: int) -> pymupdf.Page:
        """Return the PyMuPDF page for ``display_index`` with in-memory rotation applied."""
        if self._doc is None:
            raise IndexError("No document is currently open.")
        if display_index < 0 or display_index >= len(self._pages):
            raise IndexError(
                f"display_index {display_index} out of range for {len(self._pages)} pages."
            )
        entry = self._pages[display_index]
        page = self._doc[entry.source_index]
        page.set_rotation(entry.effective_rotation)
        return page

    def page_uid_at(self, display_index: int) -> int:
        """Return the stable ``page_uid`` for the page at ``display_index``."""
        if display_index < 0 or display_index >= len(self._pages):
            raise IndexError(
                f"display_index {display_index} out of range for {len(self._pages)} pages."
            )
        return self._pages[display_index].uid

    def display_index_for_uid(self, page_uid: int) -> int | None:
        """Return the current 0-based display index for ``page_uid``, or ``None``."""
        for idx, entry in enumerate(self._pages):
            if entry.uid == page_uid:
                return idx
        return None

    # ------------------------------------------------------------------
    # In-memory page operations (never write to disk)
    # ------------------------------------------------------------------

    def rotate_page(self, display_index: int, delta_degrees: int = 90) -> None:
        """Rotate the logical page at ``display_index`` in memory."""
        if display_index < 0 or display_index >= len(self._pages):
            raise IndexError(
                f"display_index {display_index} out of range for {len(self._pages)} pages."
            )
        entry = self._pages[display_index]
        entry.rotation_delta = (entry.rotation_delta + delta_degrees) % 360
        self._bump(dirty=True)

    def delete_page(self, display_index: int) -> int:
        """Remove a page in memory along with overlays bound to it."""
        if display_index < 0 or display_index >= len(self._pages):
            raise IndexError(
                f"display_index {display_index} out of range for {len(self._pages)} pages."
            )
        if len(self._pages) <= 1:
            raise InvalidInputError("Cannot delete the last remaining page of a document.")
        removed = self._pages.pop(display_index)
        self._measurements = {
            uid: item for uid, item in self._measurements.items() if item.page_uid != removed.uid
        }
        self._stamps = {
            uid: item for uid, item in self._stamps.items() if item.page_uid != removed.uid
        }
        self._annotations = {
            uid: item for uid, item in self._annotations.items() if item.page_uid != removed.uid
        }
        self._redactions = {
            uid: item for uid, item in self._redactions.items() if item.page_uid != removed.uid
        }
        self._paint_layers.pop(removed.uid, None)
        self._paint_strokes.pop(removed.uid, None)
        self._flattened_overlays = [
            item for item in self._flattened_overlays if item.page_uid != removed.uid
        ]
        prefix = f"{removed.uid}:"
        self._native_edits = {
            k: v for k, v in self._native_edits.items() if not k.startswith(prefix)
        }
        self._bump(dirty=True)
        return min(display_index, len(self._pages) - 1)

    def move_page(self, display_index: int, delta: int) -> int:
        """Swap the page at ``display_index`` with ``display_index + delta`` if in bounds."""
        if display_index < 0 or display_index >= len(self._pages):
            raise IndexError(
                f"display_index {display_index} out of range for {len(self._pages)} pages."
            )
        target = display_index + delta
        if target < 0 or target >= len(self._pages) or target == display_index:
            return display_index
        self._pages[display_index], self._pages[target] = (
            self._pages[target],
            self._pages[display_index],
        )
        self._bump(dirty=True)
        return target

    # ------------------------------------------------------------------
    # Default scale & recalculation
    # ------------------------------------------------------------------

    def set_default_calibration(
        self,
        calibration: ScaleCalibration,
        *,
        update_existing: bool = True,
    ) -> None:
        """Set the session default scale and optionally recalculate default-scale measurements."""
        self._default_calibration = calibration
        if update_existing:
            for item in self._measurements.values():
                if item.uses_default_scale:
                    item.spec = replace(item.spec, calibration=calibration)
        self._bump(dirty=True)

    # ------------------------------------------------------------------
    # Overlay CRUD (bound by stable page_uid)
    # ------------------------------------------------------------------

    def add_measurement(
        self,
        page_uid: int,
        spec: MeasurementSpec,
        *,
        uses_default_scale: bool = True,
    ) -> SessionMeasurement:
        """Add a measurement overlay bound to ``page_uid``."""
        uid = self._alloc_uid()
        entry = SessionMeasurement(
            uid=uid,
            page_uid=page_uid,
            spec=spec,
            uses_default_scale=uses_default_scale,
            z_order=self._alloc_z_order(),
        )
        self._measurements[uid] = entry
        self._bump(dirty=True)
        return entry

    def update_measurement(
        self,
        uid: int,
        spec: MeasurementSpec,
        *,
        uses_default_scale: bool | None = None,
    ) -> SessionMeasurement:
        """Update an existing measurement by ``uid``."""
        if uid not in self._measurements:
            raise KeyError(f"Measurement uid {uid} not found.")
        entry = self._measurements[uid]
        entry.spec = spec
        if uses_default_scale is not None:
            entry.uses_default_scale = uses_default_scale
        self._bump(dirty=True)
        return entry

    def remove_measurement(self, uid: int) -> bool:
        if uid not in self._measurements:
            return False
        del self._measurements[uid]
        self._bump(dirty=True)
        return True

    def get_measurement(self, uid: int) -> SessionMeasurement | None:
        return self._measurements.get(uid)

    def measurements_for_page(self, page_uid: int) -> list[SessionMeasurement]:
        return [item for item in self._measurements.values() if item.page_uid == page_uid]

    def all_measurements(self) -> list[SessionMeasurement]:
        return list(self._measurements.values())

    def add_stamp(self, page_uid: int, spec: StampSpec) -> SessionStamp:
        uid = self._alloc_uid()
        entry = SessionStamp(
            uid=uid,
            page_uid=page_uid,
            spec=spec,
            z_order=self._alloc_z_order(),
        )
        self._stamps[uid] = entry
        self._bump(dirty=True)
        return entry

    def update_stamp(self, uid: int, spec: StampSpec) -> SessionStamp:
        if uid not in self._stamps:
            raise KeyError(f"Stamp uid {uid} not found.")
        entry = self._stamps[uid]
        entry.spec = spec
        self._bump(dirty=True)
        return entry

    def remove_stamp(self, uid: int) -> bool:
        if uid not in self._stamps:
            return False
        del self._stamps[uid]
        self._bump(dirty=True)
        return True

    def get_stamp(self, uid: int) -> SessionStamp | None:
        return self._stamps.get(uid)

    def stamps_for_page(self, page_uid: int) -> list[SessionStamp]:
        return [item for item in self._stamps.values() if item.page_uid == page_uid]

    def all_stamps(self) -> list[SessionStamp]:
        return list(self._stamps.values())

    def add_annotation(self, page_uid: int, spec: AnnotationSpec) -> SessionAnnotation:
        uid = self._alloc_uid()
        entry = SessionAnnotation(
            uid=uid,
            page_uid=page_uid,
            spec=spec,
            z_order=self._alloc_z_order(),
        )
        self._annotations[uid] = entry
        self._bump(dirty=True)
        return entry

    def update_annotation(self, uid: int, spec: AnnotationSpec) -> SessionAnnotation:
        if uid not in self._annotations:
            raise KeyError(f"Annotation uid {uid} not found.")
        entry = self._annotations[uid]
        entry.spec = spec
        self._bump(dirty=True)
        return entry

    def remove_annotation(self, uid: int) -> bool:
        if uid not in self._annotations:
            return False
        del self._annotations[uid]
        self._bump(dirty=True)
        return True

    def get_annotation(self, uid: int) -> SessionAnnotation | None:
        return self._annotations.get(uid)

    def annotations_for_page(self, page_uid: int) -> list[SessionAnnotation]:
        return [item for item in self._annotations.values() if item.page_uid == page_uid]

    def all_annotations(self) -> list[SessionAnnotation]:
        return list(self._annotations.values())

    def add_redaction(self, page_uid: int, spec: RedactionBox) -> SessionRedaction:
        uid = self._alloc_uid()
        entry = SessionRedaction(
            uid=uid,
            page_uid=page_uid,
            spec=spec,
            z_order=self._alloc_z_order(),
        )
        self._redactions[uid] = entry
        self._bump(dirty=True)
        return entry

    def update_redaction(self, uid: int, spec: RedactionBox) -> SessionRedaction:
        if uid not in self._redactions:
            raise KeyError(f"Redaction uid {uid} not found.")
        entry = self._redactions[uid]
        entry.spec = spec
        self._bump(dirty=True)
        return entry

    def remove_redaction(self, uid: int) -> bool:
        if uid not in self._redactions:
            return False
        del self._redactions[uid]
        self._bump(dirty=True)
        return True

    def get_redaction(self, uid: int) -> SessionRedaction | None:
        return self._redactions.get(uid)

    def redactions_for_page(self, page_uid: int) -> list[SessionRedaction]:
        return [item for item in self._redactions.values() if item.page_uid == page_uid]

    def all_redactions(self) -> list[SessionRedaction]:
        return list(self._redactions.values())

    def clear_overlays(self) -> None:
        """Remove all measurements, stamps, annotations, and redactions from the session."""
        if (
            not self._measurements
            and not self._stamps
            and not self._annotations
            and not self._redactions
            and not self._paint_layers
            and not self._paint_strokes
            and not self._flattened_overlays
            and not self._native_edits
        ):
            return
        self._measurements.clear()
        self._stamps.clear()
        self._annotations.clear()
        self._redactions.clear()
        self._paint_layers.clear()
        self._flattened_overlays.clear()
        self._native_edits.clear()
        self._bump(dirty=True)

    # ------------------------------------------------------------------
    # Single-element flattening & experimental native PDF edits
    # ------------------------------------------------------------------

    def flatten_element(self, kind: str, uid: int) -> bool:
        """Bake one editable overlay into the static flattened layer (Undo-safe)."""
        entry: SessionMeasurement | SessionStamp | SessionAnnotation | None = None
        if kind == "measurement":
            entry = self._measurements.pop(uid, None)
        elif kind == "stamp":
            entry = self._stamps.pop(uid, None)
        elif kind == "annotation":
            entry = self._annotations.pop(uid, None)
        if entry is None:
            return False
        self._flattened_overlays.append(
            FlattenedOverlay(uid=entry.uid, page_uid=entry.page_uid, kind=kind, spec=entry.spec)
        )
        self._bump(dirty=True)
        return True

    def flattened_overlays_for_page(self, page_uid: int) -> list[FlattenedOverlay]:
        """Return all single-flattened overlays bound to ``page_uid``."""
        return [item for item in self._flattened_overlays if item.page_uid == page_uid]

    def all_flattened_overlays(self) -> list[FlattenedOverlay]:
        """Return all single-flattened overlays in the session."""
        return list(self._flattened_overlays)

    def set_native_edit(self, page_uid: int, edit: NativeObjectEdit) -> None:
        """Record or update an experimental edit for a native PDF object."""
        self._native_edits[f"{page_uid}:{edit.obj_id}"] = edit
        self._bump(dirty=True)

    def remove_native_edit(self, page_uid: int, obj_id: str) -> bool:
        """Remove a queued native edit so the original PDF object is restored."""
        key = f"{page_uid}:{obj_id}"
        if key not in self._native_edits:
            return False
        del self._native_edits[key]
        self._bump(dirty=True)
        return True

    def native_edits_for_page(self, page_uid: int) -> dict[str, NativeObjectEdit]:
        """Return queued native edits keyed by ``obj_id`` for ``page_uid``."""
        prefix = f"{page_uid}:"
        return {
            edit.obj_id: edit
            for key, edit in self._native_edits.items()
            if key.startswith(prefix)
        }

    def all_native_edits(self) -> list[tuple[int, NativeObjectEdit]]:
        """Return all queued ``(page_uid, NativeObjectEdit)`` pairs."""
        result: list[tuple[int, NativeObjectEdit]] = []
        for key, edit in self._native_edits.items():
            page_uid_str, _, _obj = key.partition(":")
            try:
                result.append((int(page_uid_str), edit))
            except ValueError:
                continue
        return result

    # ------------------------------------------------------------------
    # Unified overlay metadata: Grouping, Locking, Z-Order
    # ------------------------------------------------------------------

    def _lookup_entry(
        self, kind: str, uid: int
    ) -> SessionMeasurement | SessionStamp | SessionAnnotation | SessionRedaction | None:
        if kind == "measurement":
            return self._measurements.get(uid)
        if kind == "stamp":
            return self._stamps.get(uid)
        if kind == "annotation":
            return self._annotations.get(uid)
        if kind == "redaction":
            return self._redactions.get(uid)
        return None

    def _all_entries_for_page(
        self, page_uid: int
    ) -> list[
        tuple[
            str,
            SessionMeasurement | SessionStamp | SessionAnnotation | SessionRedaction,
        ]
    ]:
        items: list[
            tuple[
                str,
                SessionMeasurement | SessionStamp | SessionAnnotation | SessionRedaction,
            ]
        ] = []
        for m in self._measurements.values():
            if m.page_uid == page_uid:
                items.append(("measurement", m))
        for s in self._stamps.values():
            if s.page_uid == page_uid:
                items.append(("stamp", s))
        for a in self._annotations.values():
            if a.page_uid == page_uid:
                items.append(("annotation", a))
        for r in self._redactions.values():
            if r.page_uid == page_uid:
                items.append(("redaction", r))
        items.sort(key=lambda pair: pair[1].z_order)
        return items

    def get_overlay_meta(self, kind: str, uid: int) -> tuple[int, bool, int | None] | None:
        """Return ``(z_order, locked, group_id)`` for ``(kind, uid)``."""
        entry = self._lookup_entry(kind, uid)
        if entry is None:
            return None
        return (entry.z_order, entry.locked, entry.group_id)

    def is_locked(self, kind: str, uid: int) -> bool:
        entry = self._lookup_entry(kind, uid)
        return bool(entry.locked) if entry is not None else False

    def set_locked(self, keys: Sequence[tuple[str, int]], locked: bool) -> None:
        """Lock or unlock one or more overlays."""
        changed = False
        for kind, uid in keys:
            entry = self._lookup_entry(kind, uid)
            if entry is not None and entry.locked != locked:
                entry.locked = locked
                changed = True
        if changed:
            self._bump(dirty=True)

    def group_items(self, keys: Sequence[tuple[str, int]]) -> int | None:
        """Group 2+ overlays on the same page under a new ``group_id``."""
        valid: list[
            SessionMeasurement | SessionStamp | SessionAnnotation | SessionRedaction
        ] = []
        page_uids: set[int] = set()
        for kind, uid in keys:
            entry = self._lookup_entry(kind, uid)
            if entry is not None:
                valid.append(entry)
                page_uids.add(entry.page_uid)
        if len(valid) < 2 or len(page_uids) != 1:
            return None
        gid = self._alloc_group_id()
        for entry in valid:
            entry.group_id = gid
        self._bump(dirty=True)
        return gid

    def ungroup_items(self, keys: Sequence[tuple[str, int]]) -> None:
        """Remove group association from all overlays sharing group IDs with ``keys``."""
        target_gids: set[int] = set()
        for kind, uid in keys:
            entry = self._lookup_entry(kind, uid)
            if entry is not None and entry.group_id is not None:
                target_gids.add(entry.group_id)
        if not target_gids:
            return
        for store in (self._measurements, self._stamps, self._annotations, self._redactions):
            for entry in store.values():
                if entry.group_id in target_gids:
                    entry.group_id = None
        self._bump(dirty=True)

    def group_members(self, group_id: int) -> list[tuple[str, int]]:
        """Return all ``(kind, uid)`` keys belonging to ``group_id``."""
        members: list[tuple[str, int]] = []
        for kind, store in (
            ("measurement", self._measurements),
            ("stamp", self._stamps),
            ("annotation", self._annotations),
            ("redaction", self._redactions),
        ):
            for uid, entry in store.items():
                if entry.group_id == group_id:
                    members.append((kind, uid))
        return members

    def change_z_order(self, kind: str, uid: int, action: str) -> bool:
        """Reorder an overlay's Z-order among overlays on the same page.

        ``action`` must be one of ``'front'``, ``'forward'``, ``'backward'``, ``'back'``.
        """
        entry = self._lookup_entry(kind, uid)
        if entry is None:
            return False
        ordered = self._all_entries_for_page(entry.page_uid)
        idx = next((i for i, (k, e) in enumerate(ordered) if k == kind and e.uid == uid), -1)
        if idx < 0:
            return False

        if action == "front":
            if idx == len(ordered) - 1:
                return False
            pair = ordered.pop(idx)
            ordered.append(pair)
        elif action == "forward":
            if idx == len(ordered) - 1:
                return False
            ordered[idx], ordered[idx + 1] = ordered[idx + 1], ordered[idx]
        elif action == "backward":
            if idx == 0:
                return False
            ordered[idx], ordered[idx - 1] = ordered[idx - 1], ordered[idx]
        elif action == "back":
            if idx == 0:
                return False
            pair = ordered.pop(idx)
            ordered.insert(0, pair)
        else:
            return False

        for new_z, (_k, item) in enumerate(ordered, start=1):
            item.z_order = new_z
        self._next_z_order = max(self._next_z_order, len(ordered) + 1)
        self._bump(dirty=True)
        return True

    # ------------------------------------------------------------------
    # Non-destructive export
    # ------------------------------------------------------------------

    def save_copy(
        self,
        output_path: Path,
        *,
        flatten: bool = False,
        allow_overwrite: bool = False,
    ) -> OperationResult:
        """Export the current session state to ``output_path`` without touching the source file."""
        if self._path is None or self._doc is None:
            raise InvalidInputError("No document is currently open.")

        resolved_output = ensure_safe_output_path(
            output_path,
            [self._path],
            allow_overwrite=allow_overwrite,
        )
        resolved_output.parent.mkdir(parents=True, exist_ok=True)

        temp_files: list[Path] = []

        def _make_temp_pdf(tag: str) -> Path:
            name = f".{resolved_output.stem}.{tag}.{uuid4().hex[:8]}.tmp.pdf"
            tmp = resolved_output.parent / name
            temp_files.append(tmp)
            return tmp

        try:
            base_tmp = _make_temp_pdf("base")
            paint_layers_applied = 0
            with open_pdf(self._path, password=self._password) as src_doc:
                src_page_count = src_doc.page_count
                src_meta = dict(src_doc.metadata or {})
                with pymupdf.open() as out_doc:
                    for entry in self._pages:
                        out_doc.insert_pdf(
                            src_doc,
                            from_page=entry.source_index,
                            to_page=entry.source_index,
                        )
                        out_doc[-1].set_rotation(entry.effective_rotation)
                        paint_png = self._paint_layers.get(entry.uid)
                        if paint_png:
                            out_doc[-1].insert_image(
                                out_doc[-1].rect,
                                stream=paint_png,
                                overlay=True,
                            )
                            paint_layers_applied += 1

                    src_meta["keywords"] = _merge_scale_into_keywords(
                        src_meta.get("keywords"),
                        self._default_calibration,
                    )
                    out_doc.set_metadata(src_meta)
                    valid_bm = [
                        b for b in self._bookmarks if 1 <= b.page_number <= len(self._pages)
                    ]
                    if valid_bm:
                        out_doc.set_toc(normalize_toc_levels(valid_bm))
                    out_doc.save(base_tmp, garbage=4, deflate=True)

            page_edits_applied = (
                len(self._pages) != src_page_count
                or any(entry.rotation_delta != 0 for entry in self._pages)
                or [entry.source_index for entry in self._pages] != list(range(src_page_count))
            )

            # Map overlays sorted by z_order to current 1-based display page numbers.
            mapped_measurements: list[MeasurementSpec] = []
            for m in sorted(self._measurements.values(), key=lambda e: e.z_order):
                disp_idx = self.display_index_for_uid(m.page_uid)
                if disp_idx is not None:
                    mapped_measurements.append(replace(m.spec, page_number=disp_idx + 1))

            mapped_stamps: list[StampSpec] = []
            for s in sorted(self._stamps.values(), key=lambda e: e.z_order):
                disp_idx = self.display_index_for_uid(s.page_uid)
                if disp_idx is not None:
                    new_placement = replace(s.spec.placement, page_number=disp_idx + 1)
                    mapped_stamps.append(replace(s.spec, placement=new_placement))

            mapped_annotations: list[AnnotationSpec] = []
            for a in sorted(self._annotations.values(), key=lambda e: e.z_order):
                disp_idx = self.display_index_for_uid(a.page_uid)
                if disp_idx is not None:
                    mapped_annotations.append(replace(a.spec, page_number=disp_idx + 1))

            mapped_redactions: list[RedactionBox] = []
            for r in sorted(self._redactions.values(), key=lambda e: e.z_order):
                disp_idx = self.display_index_for_uid(r.page_uid)
                if disp_idx is not None:
                    mapped_redactions.append(replace(r.spec, page_number=disp_idx + 1))

            current_tmp = base_tmp

            # Apply experimental edits to pre-existing native PDF objects first.
            mapped_native_edits: list[NativeObjectEdit] = []
            for page_uid, edit in self.all_native_edits():
                disp_idx = self.display_index_for_uid(page_uid)
                if disp_idx is not None:
                    mapped_native_edits.append(replace(edit, page_number=disp_idx + 1))
            if mapped_native_edits:
                native_tmp = _make_temp_pdf("native")
                apply_native_object_edits(
                    current_tmp,
                    native_tmp,
                    mapped_native_edits,
                    allow_overwrite=True,
                )
                current_tmp = native_tmp

            # Apply & selectively flatten single-element flattened overlays before editable ones.
            flat_meas: list[MeasurementSpec] = []
            flat_annots: list[AnnotationSpec] = []
            flat_stamps: list[StampSpec] = []
            for fo in self._flattened_overlays:
                disp_idx = self.display_index_for_uid(fo.page_uid)
                if disp_idx is None:
                    continue
                if fo.kind == "measurement" and isinstance(fo.spec, MeasurementSpec):
                    flat_meas.append(replace(fo.spec, page_number=disp_idx + 1))
                elif fo.kind == "annotation" and isinstance(fo.spec, AnnotationSpec):
                    flat_annots.append(replace(fo.spec, page_number=disp_idx + 1))
                elif fo.kind == "stamp" and isinstance(fo.spec, StampSpec):
                    new_placement = replace(fo.spec.placement, page_number=disp_idx + 1)
                    flat_stamps.append(replace(fo.spec, placement=new_placement))
            if flat_meas or flat_annots or flat_stamps:
                if flat_meas:
                    fm_tmp = _make_temp_pdf("fmeas")
                    apply_measurements(current_tmp, fm_tmp, flat_meas, allow_overwrite=True)
                    current_tmp = fm_tmp
                if flat_annots:
                    fa_tmp = _make_temp_pdf("fannot")
                    apply_annotations(current_tmp, fa_tmp, flat_annots, allow_overwrite=True)
                    current_tmp = fa_tmp
                if flat_stamps:
                    fs_tmp = _make_temp_pdf("fstamp")
                    apply_stamps(current_tmp, fs_tmp, flat_stamps, allow_overwrite=True)
                    current_tmp = fs_tmp
                sf_tmp = _make_temp_pdf("sflat")
                flatten_pdf(
                    current_tmp,
                    sf_tmp,
                    FlattenConfig(mode=FlattenMode.VECTOR, allow_overwrite=True),
                )
                current_tmp = sf_tmp

            if mapped_measurements:
                meas_tmp = _make_temp_pdf("meas")
                apply_measurements(current_tmp, meas_tmp, mapped_measurements, allow_overwrite=True)
                current_tmp = meas_tmp

            if mapped_annotations:
                annot_tmp = _make_temp_pdf("annot")
                apply_annotations(current_tmp, annot_tmp, mapped_annotations, allow_overwrite=True)
                current_tmp = annot_tmp

            if mapped_stamps:
                stamp_tmp = _make_temp_pdf("stamp")
                apply_stamps(current_tmp, stamp_tmp, mapped_stamps, allow_overwrite=True)
                current_tmp = stamp_tmp

            if flatten:
                flat_tmp = _make_temp_pdf("flat")
                flatten_pdf(
                    current_tmp,
                    flat_tmp,
                    FlattenConfig(mode=FlattenMode.VECTOR, allow_overwrite=True),
                )
                current_tmp = flat_tmp

            if mapped_redactions:
                redact_tmp = _make_temp_pdf("redact")
                apply_redactions(
                    current_tmp,
                    redact_tmp,
                    mapped_redactions,
                    RedactionConfig(allow_overwrite=True),
                )
                current_tmp = redact_tmp

            os.replace(current_tmp, resolved_output)
        finally:
            for tmp in temp_files:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)

        metrics: dict[str, MetricValue] = {
            "pages_output": len(self._pages),
            "page_edits_applied": page_edits_applied,
            "measurements_applied": len(mapped_measurements),
            "annotations_applied": len(mapped_annotations),
            "stamps_applied": len(mapped_stamps),
            "redactions_applied": len(mapped_redactions),
            "single_items_flattened": len(flat_meas) + len(flat_annots) + len(flat_stamps),
            "native_edits_applied": len(mapped_native_edits),
            "paint_layers_applied": paint_layers_applied,
            "flattened": flatten,
        }

        return OperationResult(
            operation="session_save_copy",
            input_paths=(self._path,),
            output_paths=(resolved_output,),
            status=OperationStatus.SUCCESS,
            metrics=metrics,
        )
