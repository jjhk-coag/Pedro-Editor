"""High-speed async PDF viewport renderer backed by C++ QPdfPageRenderer (PDFium)."""

from __future__ import annotations

import contextlib
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from enum import IntEnum
from pathlib import Path

import pymupdf
from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QObject,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    Signal,
)
from PySide6.QtGui import QImage, QPainter

try:
    from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions, QPdfPageRenderer

    HAS_QTPDF = True
except Exception:  # pragma: no cover - fallback if QtPdf is missing
    QPdfDocument = None  # type: ignore[assignment,misc]
    QPdfDocumentRenderOptions = None  # type: ignore[assignment,misc]
    QPdfPageRenderer = None  # type: ignore[assignment,misc]
    HAS_QTPDF = False

MAX_VIEWPORT_BITMAP_SIDE = 4096
_QTPDF_MAX_SCALED_SIDE = 600_000
_MAX_OPEN_DOCS = 3
_SLOW_PAGE_THRESHOLD_MS = 25.0
_DRAFT_SCALE_FACTOR = 0.5
_MAX_SPECULATIVE_QUEUE = 6


class RenderPriority(IntEnum):
    """Strict render dispatch priorities (lower value = higher priority)."""

    INTERACTIVE_VP = 0
    CTRL_PREBAKE = 1
    HOVER_FOVEA = 2
    SETTLE_LOOKAHEAD = 3
    L1_HIRES = 4


@dataclass(frozen=True)
class ViewportRenderRequest:
    """Immutable request describing one clipped viewport render."""

    generation: int
    doc_key: str
    pdf_bytes: bytes | None
    doc_path: Path | None
    source_page_index: int
    rotation_delta: int
    page_width_pt: float
    page_height_pt: float
    zoom: float
    dpr: float
    clip_scene_rect: QRectF
    draft: bool = False
    aa_clip_scene_rect: QRectF | None = None
    priority: int = RenderPriority.INTERACTIVE_VP
    speculative: bool = False
    cache_bucket: str = "vp"
    slot_tag: str = ""


@dataclass(frozen=True)
class FullPageRenderRequest:
    """Immutable request describing one full-page Hi-Res (L1 mipmap) render."""

    generation: int
    doc_key: str
    pdf_bytes: bytes | None
    doc_path: Path | None
    source_page_index: int
    rotation_delta: int
    page_width_pt: float
    page_height_pt: float
    max_dim: int = 10240
    max_pixels: int = 28_000_000


def _qtpdf_rotation(rotation_delta: int) -> object:
    r = rotation_delta % 360
    if r == 90:
        return QPdfDocumentRenderOptions.Rotation.Clockwise90
    if r == 180:
        return QPdfDocumentRenderOptions.Rotation.Clockwise180
    if r == 270:
        return QPdfDocumentRenderOptions.Rotation.Clockwise270
    return QPdfDocumentRenderOptions.Rotation.None_


def _composite_on_white_rgb32(img: QImage) -> QImage:
    """Composite transparent-paper PDFium ARGB32 output onto opaque white RGB32.

    QtPdf/PDFium renders page paper as transparent ``(0, 0, 0, 0)``. Converting
    directly to ``Format_RGB32`` turns paper solid black; compositing white
    behind the image in-place with ``CompositionMode_DestinationOver`` preserves
    exact white paper, avoids a second full-frame allocation, prevents L2-over-L1
    ghosting, and enables zero-copy ``0.01 ms`` ``QPixmap.fromImage`` uploads.
    """
    if img.isNull() or img.format() == QImage.Format.Format_RGB32:
        return img
    if not img.hasAlphaChannel():
        return img.convertToFormat(QImage.Format.Format_RGB32)
    if img.format() in (
        QImage.Format.Format_ARGB32,
        QImage.Format.Format_ARGB32_Premultiplied,
    ):
        painter = QPainter(img)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOver)
        painter.fillRect(img.rect(), Qt.GlobalColor.white)
        painter.end()
        if img.reinterpretAsFormat(QImage.Format.Format_RGB32):
            return img
    out = QImage(img.size(), QImage.Format.Format_RGB32)
    out.fill(Qt.GlobalColor.white)
    painter = QPainter(out)
    painter.drawImage(0, 0, img)
    painter.end()
    return out


def _compute_viewport_geometry(
    req: ViewportRenderRequest,
) -> tuple[QRectF, float, int, int, int, int, int, int] | None:
    """Compute clipped target rect and pixel geometry for ``req``."""
    page_bounds = QRectF(0.0, 0.0, max(1.0, req.page_width_pt), max(1.0, req.page_height_pt))
    clip = req.clip_scene_rect.intersected(page_bounds)
    if clip.isEmpty() or clip.width() < 0.25 or clip.height() < 0.25:
        return None

    eff_scale = max(0.05, float(req.zoom) * max(1.0, float(req.dpr)))
    if req.draft:
        eff_scale = max(0.05, eff_scale * _DRAFT_SCALE_FACTOR)
    est_w = clip.width() * eff_scale
    est_h = clip.height() * eff_scale
    max_est = max(est_w, est_h, 1.0)
    # Leave 2 px headroom so outward floor/ceil pixel snapping stays <= MAX_VIEWPORT_BITMAP_SIDE
    max_side_limit = float(MAX_VIEWPORT_BITMAP_SIDE - 2)
    if max_est > max_side_limit:
        eff_scale *= max_side_limit / max_est

    # Snap outward (floor/ceil) so actual_rect always fully covers clip without 0.5 px edge misses
    clip_x = max(0, math.floor(clip.left() * eff_scale))
    clip_y = max(0, math.floor(clip.top() * eff_scale))
    clip_r = math.ceil(clip.right() * eff_scale)
    clip_b = math.ceil(clip.bottom() * eff_scale)
    clip_w = max(1, min(MAX_VIEWPORT_BITMAP_SIDE, clip_r - clip_x))
    clip_h = max(1, min(MAX_VIEWPORT_BITMAP_SIDE, clip_b - clip_y))
    scaled_w = max(clip_x + clip_w, round(req.page_width_pt * eff_scale))
    scaled_h = max(clip_y + clip_h, round(req.page_height_pt * eff_scale))
    actual_sx = scaled_w / max(1.0, float(req.page_width_pt))
    actual_sy = scaled_h / max(1.0, float(req.page_height_pt))
    actual_rect = QRectF(
        clip_x / actual_sx,
        clip_y / actual_sy,
        clip_w / actual_sx,
        clip_h / actual_sy,
    )
    return (actual_rect, eff_scale, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h)


def _compute_full_page_geometry(req: FullPageRenderRequest) -> tuple[float, int, int]:
    """Compute bounded full-page Hi-Res (L1) pixel dimensions and scale."""
    w_pt = max(1.0, float(req.page_width_pt))
    h_pt = max(1.0, float(req.page_height_pt))
    scale = min(
        req.max_dim / max(w_pt, h_pt),
        math.sqrt(max(1, req.max_pixels) / (w_pt * h_pt)),
    )
    scale = max(0.25, min(4.0, scale))
    pw = max(1, round(w_pt * scale))
    ph = max(1, round(h_pt * scale))
    actual_scale = pw / w_pt
    return (actual_scale, pw, ph)


def _build_qtpdf_viewport_options(
    req: ViewportRenderRequest,
    clip_x: int,
    clip_y: int,
    clip_w: int,
    clip_h: int,
    scaled_w: int,
    scaled_h: int,
) -> object:
    opts = QPdfDocumentRenderOptions()
    opts.setRotation(_qtpdf_rotation(req.rotation_delta))  # type: ignore[arg-type]
    if req.draft:
        opts.setRenderFlags(
            QPdfDocumentRenderOptions.RenderFlag.Annotations
            | QPdfDocumentRenderOptions.RenderFlag.PathAliased
            | QPdfDocumentRenderOptions.RenderFlag.TextAliased
            | QPdfDocumentRenderOptions.RenderFlag.ImageAliased
        )
    else:
        opts.setRenderFlags(
            QPdfDocumentRenderOptions.RenderFlag.Annotations
            | QPdfDocumentRenderOptions.RenderFlag.OptimizedForLcd
        )
    opts.setScaledSize(QSize(scaled_w, scaled_h))
    # Compensate for QtPdf's QRect::right()-left() (inclusive right/bottom) off-by-one in
    # scaledClipRect so clipped viewport & fovea renders align to 0.000 px with L1 and overlays.
    opts.setScaledClipRect(QRect(clip_x, clip_y, clip_w + 1, clip_h + 1))
    return opts


def _build_qtpdf_full_options(rotation_delta: int) -> object:
    opts = QPdfDocumentRenderOptions()
    opts.setRotation(_qtpdf_rotation(rotation_delta))  # type: ignore[arg-type]
    opts.setRenderFlags(
        QPdfDocumentRenderOptions.RenderFlag.Annotations
        | QPdfDocumentRenderOptions.RenderFlag.OptimizedForLcd
    )
    return opts


def _open_qtpdf_from_bytes(
    parent: QObject, pdf_bytes: bytes
) -> tuple[object, QByteArray, QBuffer] | None:
    """Open an in-memory ``QPdfDocument`` with zero Windows file locks.

    ``QPdfDocument.load(QIODevice*)`` returns ``void`` (``None`` in Python), so
    readiness MUST be verified via ``status()`` and ``error()``.
    """
    if not HAS_QTPDF:
        return None
    qdoc = QPdfDocument(parent)
    ba = QByteArray(pdf_bytes)
    buf = QBuffer(ba, parent)
    if not buf.open(QIODevice.OpenModeFlag.ReadOnly):
        return None
    qdoc.load(buf)
    if (
        qdoc.status() != QPdfDocument.Status.Ready
        or qdoc.error() != QPdfDocument.Error.None_
        or qdoc.pageCount() <= 0
    ):
        with contextlib.suppress(Exception):
            qdoc.close()
        with contextlib.suppress(Exception):
            buf.close()
        return None
    return (qdoc, ba, buf)


class _PdfViewportWorker(QObject):
    """Fallback worker running in a dedicated QThread (for >64MB/PyMuPDF fallback & unit tests)."""

    rendered = Signal(int, str, int, float, object, object, bool)
    speculative_rendered = Signal(int, str, int, float, object, object, str)
    full_page_rendered = Signal(int, str, int, float, object)

    def __init__(
        self,
        lock: threading.Lock,
        state: dict[str, object],
    ) -> None:
        super().__init__()
        self._lock = lock
        self._state = state
        # Keep (QPdfDocument, QByteArray, QBuffer) alive together (zero Windows file locks!)
        self._docs: OrderedDict[str, tuple[object, QByteArray, QBuffer]] = OrderedDict()
        self._mupdf_docs: dict[str, tuple[pymupdf.Document, dict[int, object]]] = {}

    def invalidate(self, doc_key: str) -> None:
        entry = self._docs.pop(doc_key, None)
        if entry is not None:
            qdoc, _ba, buf = entry
            with contextlib.suppress(Exception):
                qdoc.close()  # type: ignore[attr-defined]
            with contextlib.suppress(Exception):
                buf.close()
        mu_entry = self._mupdf_docs.pop(doc_key, None)
        if mu_entry is not None:
            mu_doc, _dls = mu_entry
            with contextlib.suppress(Exception):
                mu_doc.close()

    def close_all(self) -> None:
        for key in list(self._docs.keys()):
            self.invalidate(key)
        for key in list(self._mupdf_docs.keys()):
            self.invalidate(key)

    def process_pending(self) -> None:
        while True:
            req: ViewportRenderRequest | None = None
            spec_req: ViewportRenderRequest | None = None
            full_req: FullPageRenderRequest | None = None
            with self._lock:
                # Strict priority: INTERACTIVE_VP > speculative (by priority) > L1_HIRES
                pending_vp: ViewportRenderRequest | None = self._state.get("pending")  # type: ignore[assignment]
                if pending_vp is not None:
                    req = pending_vp
                    self._state["pending"] = None
                else:
                    pending_spec: list[ViewportRenderRequest] = self._state.get("pending_spec")  # type: ignore[assignment]
                    if pending_spec:
                        best_idx = min(
                            range(len(pending_spec)),
                            key=lambda idx: int(pending_spec[idx].priority),
                        )
                        spec_req = pending_spec.pop(best_idx)
                    else:
                        pending_full: FullPageRenderRequest | None = self._state.get("pending_full")  # type: ignore[assignment]
                        if pending_full is not None:
                            full_req = pending_full
                            self._state["pending_full"] = None
                        else:
                            self._state["busy"] = False
                            return
            if req is not None:
                try:
                    result = self._render_one(req)
                except Exception:
                    result = None
                if result is not None:
                    actual_rect, img = result
                    self.rendered.emit(
                        req.generation,
                        req.doc_key,
                        req.source_page_index,
                        req.zoom,
                        actual_rect,
                        img,
                        req.draft,
                    )
                    if req.draft:
                        with self._lock:
                            if self._state.get("pending") is None:
                                aa_clip = (
                                    req.aa_clip_scene_rect
                                    if req.aa_clip_scene_rect is not None
                                    else req.clip_scene_rect
                                )
                                self._state["pending"] = ViewportRenderRequest(
                                    generation=req.generation,
                                    doc_key=req.doc_key,
                                    pdf_bytes=req.pdf_bytes,
                                    doc_path=req.doc_path,
                                    source_page_index=req.source_page_index,
                                    rotation_delta=req.rotation_delta,
                                    page_width_pt=req.page_width_pt,
                                    page_height_pt=req.page_height_pt,
                                    zoom=req.zoom,
                                    dpr=req.dpr,
                                    clip_scene_rect=aa_clip,
                                    draft=False,
                                )
            elif spec_req is not None:
                try:
                    spec_result = self._render_one(spec_req)
                except Exception:
                    spec_result = None
                if spec_result is not None:
                    actual_rect, img = spec_result
                    self.speculative_rendered.emit(
                        spec_req.generation,
                        spec_req.doc_key,
                        spec_req.source_page_index,
                        spec_req.zoom,
                        actual_rect,
                        img,
                        spec_req.cache_bucket,
                    )
            elif full_req is not None:
                try:
                    full_result = self._render_full_page(full_req)
                except Exception:
                    full_result = None
                if full_result is not None:
                    actual_scale, img = full_result
                    self.full_page_rendered.emit(
                        full_req.generation,
                        full_req.doc_key,
                        full_req.source_page_index,
                        actual_scale,
                        img,
                    )

    def _get_or_open_qtpdf(self, doc_key: str, pdf_bytes: bytes) -> object | None:
        if not HAS_QTPDF:
            return None
        existing = self._docs.get(doc_key)
        if existing is not None:
            self._docs.move_to_end(doc_key)
            return existing[0]
        while len(self._docs) >= _MAX_OPEN_DOCS:
            oldest = next(iter(self._docs.keys()))
            self.invalidate(oldest)
        opened = _open_qtpdf_from_bytes(self, pdf_bytes)
        if opened is None:
            return None
        self._docs[doc_key] = opened
        return opened[0]

    def _render_one(self, req: ViewportRenderRequest) -> tuple[QRectF, QImage] | None:
        geom = _compute_viewport_geometry(req)
        if geom is None:
            return None
        actual_rect, eff_scale, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h = geom

        # Primary engine: native C++ Google PDFium
        if (
            HAS_QTPDF
            and req.pdf_bytes is not None
            and scaled_w <= _QTPDF_MAX_SCALED_SIDE
            and scaled_h <= _QTPDF_MAX_SCALED_SIDE
        ):
            qdoc = self._get_or_open_qtpdf(req.doc_key, req.pdf_bytes)
            if qdoc is not None and 0 <= req.source_page_index < qdoc.pageCount():  # type: ignore[attr-defined]
                opts = _build_qtpdf_viewport_options(
                    req, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h
                )
                img = qdoc.render(  # type: ignore[attr-defined]
                    req.source_page_index, QSize(clip_w, clip_h), opts
                )
                if isinstance(img, QImage) and not img.isNull():
                    return (actual_rect, _composite_on_white_rgb32(img))

        # Fallback: PyMuPDF DisplayList (for >64MB files or if QtPdf cannot load)
        mu_entry = self._mupdf_docs.get(req.doc_key)
        if mu_entry is None:
            if req.pdf_bytes is not None:
                mu_doc = pymupdf.open(stream=req.pdf_bytes, filetype="pdf")
            elif req.doc_path is not None:
                mu_doc = pymupdf.open(req.doc_path)
            else:
                return None
            mu_entry = (mu_doc, {})
            self._mupdf_docs[req.doc_key] = mu_entry
        mu_doc, dls = mu_entry
        if not (0 <= req.source_page_index < mu_doc.page_count):
            return None
        page = mu_doc[req.source_page_index]
        rot = (int(page.rotation) + req.rotation_delta) % 360
        dl_key = req.source_page_index * 4 + (rot // 90)
        dl = dls.get(dl_key)
        if dl is None:
            page.set_rotation(rot)
            dl = page.get_displaylist()
            dls[dl_key] = dl
        mu_clip = pymupdf.Rect(
            actual_rect.left(), actual_rect.top(), actual_rect.right(), actual_rect.bottom()
        )
        pix = dl.get_pixmap(  # type: ignore[attr-defined]
            matrix=pymupdf.Matrix(eff_scale, eff_scale),
            clip=mu_clip,
            alpha=False,
        )
        img = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).convertToFormat(QImage.Format.Format_RGB32)
        return (actual_rect, img)

    def _render_full_page(self, req: FullPageRenderRequest) -> tuple[float, QImage] | None:
        actual_scale, pw, ph = _compute_full_page_geometry(req)

        # Primary engine: native C++ Google PDFium
        if HAS_QTPDF and req.pdf_bytes is not None:
            qdoc = self._get_or_open_qtpdf(req.doc_key, req.pdf_bytes)
            if qdoc is not None and 0 <= req.source_page_index < qdoc.pageCount():  # type: ignore[attr-defined]
                opts = _build_qtpdf_full_options(req.rotation_delta)
                img = qdoc.render(req.source_page_index, QSize(pw, ph), opts)  # type: ignore[attr-defined]
                if isinstance(img, QImage) and not img.isNull():
                    return (actual_scale, _composite_on_white_rgb32(img))

        # Fallback: PyMuPDF DisplayList
        mu_entry = self._mupdf_docs.get(req.doc_key)
        if mu_entry is None:
            if req.pdf_bytes is not None:
                mu_doc = pymupdf.open(stream=req.pdf_bytes, filetype="pdf")
            elif req.doc_path is not None:
                mu_doc = pymupdf.open(req.doc_path)
            else:
                return None
            mu_entry = (mu_doc, {})
            self._mupdf_docs[req.doc_key] = mu_entry
        mu_doc, dls = mu_entry
        if not (0 <= req.source_page_index < mu_doc.page_count):
            return None
        page = mu_doc[req.source_page_index]
        rot = (int(page.rotation) + req.rotation_delta) % 360
        dl_key = req.source_page_index * 4 + (rot // 90)
        dl = dls.get(dl_key)
        if dl is None:
            page.set_rotation(rot)
            dl = page.get_displaylist()
            dls[dl_key] = dl
        pix = dl.get_pixmap(  # type: ignore[attr-defined]
            matrix=pymupdf.Matrix(actual_scale, actual_scale),
            alpha=False,
        )
        img = QImage(
            pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
        ).convertToFormat(QImage.Format.Format_RGB32)
        return (actual_scale, img)


class AsyncPdfViewportRenderer(QObject):
    """Zero-GIL async PDF renderer powered by C++ ``QPdfPageRenderer(MultiThreaded)``.

    Uses a strict 1-in-flight latest-wins gate so rapid zoom bursts never pile up
    stale FIFO render jobs. Falls back to the PyMuPDF ``QThread`` worker only for
    ``>64 MB`` files, extreme scales beyond QtPdf's limit, or unreadable streams.
    """

    viewport_ready = Signal(int, str, int, float, object, object)
    viewport_draft_ready = Signal(int, str, int, float, object, object)
    speculative_ready = Signal(int, str, int, float, object, object, str)
    full_page_ready = Signal(int, str, int, float, object)
    _trigger_worker = Signal()
    _invalidate_signal = Signal(str)
    _close_all_signal = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._shut_down = False

        # Primary engine: pure C++ QPdfPageRenderer (0 ms Python GIL stall!)
        self._qtpdf_docs: OrderedDict[str, tuple[object, QByteArray, QBuffer]] = OrderedDict()
        self._qtpdf_active_doc_key: str | None = None
        self._qtpdf_deferred_evict: set[str] = set()
        self._qtpdf_in_flight: (
            tuple[int, str, ViewportRenderRequest | FullPageRenderRequest, object, float] | None
        ) = None
        self._qtpdf_pending_vp: ViewportRenderRequest | None = None
        self._qtpdf_spec_queue: list[ViewportRenderRequest] = []
        self._qtpdf_pending_full: FullPageRenderRequest | None = None
        self._page_render_ms: dict[tuple[str, int], float] = {}
        self._qtpdf_renderer: object | None = None
        if HAS_QTPDF and QPdfPageRenderer is not None:
            pr = QPdfPageRenderer(self)
            pr.setRenderMode(QPdfPageRenderer.RenderMode.MultiThreaded)
            pr.pageRendered.connect(self._on_qtpdf_page_rendered)
            self._qtpdf_renderer = pr

        # Fallback worker thread (lazy start on first fallback submission; always available
        # for unit tests invoking renderer._worker._render_one directly).
        self._lock = threading.Lock()
        self._state: dict[str, object] = {
            "pending": None,
            "pending_spec": [],
            "pending_full": None,
            "busy": False,
        }
        self._thread = QThread(self)
        self._worker = _PdfViewportWorker(self._lock, self._state)
        self._worker.moveToThread(self._thread)
        self._trigger_worker.connect(
            self._worker.process_pending, Qt.ConnectionType.QueuedConnection
        )
        self._invalidate_signal.connect(self._worker.invalidate, Qt.ConnectionType.QueuedConnection)
        self._close_all_signal.connect(self._worker.close_all, Qt.ConnectionType.QueuedConnection)
        self._worker.rendered.connect(
            self._on_fallback_rendered, Qt.ConnectionType.QueuedConnection
        )
        self._worker.speculative_rendered.connect(
            self._on_fallback_speculative_rendered, Qt.ConnectionType.QueuedConnection
        )
        self._worker.full_page_rendered.connect(
            self.full_page_ready.emit, Qt.ConnectionType.QueuedConnection
        )

    def _ensure_fallback_thread(self) -> None:
        if not self._shut_down and not self._thread.isRunning():
            self._thread.start()

    def _on_fallback_rendered(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: object,
        img: object,
        is_draft: bool,
    ) -> None:
        if self._shut_down:
            return
        if is_draft:
            self.viewport_draft_ready.emit(gen, doc_key, source_page_index, zoom, rect, img)
        else:
            self.viewport_ready.emit(gen, doc_key, source_page_index, zoom, rect, img)

    def _on_fallback_speculative_rendered(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: object,
        img: object,
        cache_bucket: str,
    ) -> None:
        if self._shut_down:
            return
        self.speculative_ready.emit(gen, doc_key, source_page_index, zoom, rect, img, cache_bucket)

    def page_render_ms(self, doc_key: str, source_page_index: int) -> float:
        """Return exponential moving average of full-res AA viewport render time (ms)."""
        return self._page_render_ms.get((doc_key, source_page_index), 0.0)

    def is_slow_page(self, doc_key: str, source_page_index: int) -> bool:
        """Return True when adaptive 2-pass draft→AA should be used for this page."""
        return self.page_render_ms(doc_key, source_page_index) >= _SLOW_PAGE_THRESHOLD_MS

    def is_busy(self) -> bool:
        """Return True while a C++ QtPdf render is currently in flight."""
        return self._qtpdf_in_flight is not None

    def in_flight_priority(self) -> int | None:
        """Return the ``RenderPriority`` of the currently executing QtPdf render, if any."""
        in_flight = self._qtpdf_in_flight
        if in_flight is None:
            return None
        _rid, kind, req, _meta, _t0 = in_flight
        if kind == "full":
            return int(RenderPriority.L1_HIRES)
        if isinstance(req, ViewportRenderRequest):
            return int(req.priority)
        return int(RenderPriority.INTERACTIVE_VP)

    def has_interactive_vp_work(self) -> bool:
        """Return True when an INTERACTIVE_VP job is currently in flight or queued."""
        if self._qtpdf_pending_vp is not None:
            return True
        if self._qtpdf_in_flight is not None and self._qtpdf_in_flight[1] == "vp":
            return True
        with self._lock:
            return self._state.get("pending") is not None

    def has_active_interactive_or_ctrl(self) -> bool:
        """Return True when interactive viewport or Ctrl-prebake work is active or queued."""
        if self._qtpdf_pending_vp is not None:
            return True
        prio = self.in_flight_priority()
        if prio is not None and prio <= int(RenderPriority.CTRL_PREBAKE):
            return True
        return any(
            int(r.priority) <= int(RenderPriority.CTRL_PREBAKE) for r in self._qtpdf_spec_queue
        )

    def pending_speculative_count(self) -> int:
        """Return number of queued speculative renders waiting in the priority queue."""
        return len(self._qtpdf_spec_queue)

    @staticmethod
    def _enqueue_spec_item(
        queue: list[ViewportRenderRequest], req: ViewportRenderRequest
    ) -> None:
        if int(req.priority) <= int(RenderPriority.CTRL_PREBAKE):
            queue[:] = [r for r in queue if int(r.priority) < int(RenderPriority.HOVER_FOVEA)]
        if req.slot_tag:
            for idx, existing in enumerate(queue):
                if existing.slot_tag == req.slot_tag:
                    queue[idx] = req
                    return
        queue.append(req)
        while len(queue) > _MAX_SPECULATIVE_QUEUE:
            worst_idx = max(
                range(len(queue)),
                key=lambda idx: (int(queue[idx].priority), -idx),
            )
            queue.pop(worst_idx)

    def _record_render_ms(self, doc_key: str, source_page_index: int, elapsed_ms: float) -> None:
        key = (doc_key, source_page_index)
        prev = self._page_render_ms.get(key)
        if prev is None:
            self._page_render_ms[key] = elapsed_ms
        else:
            self._page_render_ms[key] = 0.65 * elapsed_ms + 0.35 * prev

    def _close_qtpdf_entry(self, doc_key: str) -> None:
        entry = self._qtpdf_docs.pop(doc_key, None)
        if entry is None:
            return
        if self._qtpdf_active_doc_key == doc_key and self._qtpdf_renderer is not None:
            self._qtpdf_renderer.setDocument(None)  # type: ignore[attr-defined]
            self._qtpdf_active_doc_key = None
        qdoc, _ba, buf = entry
        with contextlib.suppress(Exception):
            qdoc.close()  # type: ignore[attr-defined]
        with contextlib.suppress(Exception):
            buf.close()

    def _flush_deferred_evicts(self) -> None:
        if self._qtpdf_in_flight is not None or not self._qtpdf_deferred_evict:
            return
        for key in list(self._qtpdf_deferred_evict):
            self._qtpdf_deferred_evict.discard(key)
            self._close_qtpdf_entry(key)

    def _get_or_open_qtpdf_doc(self, doc_key: str, pdf_bytes: bytes) -> object | None:
        if self._qtpdf_renderer is None:
            return None
        existing = self._qtpdf_docs.get(doc_key)
        if existing is not None:
            self._qtpdf_docs.move_to_end(doc_key)
            return existing[0]
        while len(self._qtpdf_docs) >= _MAX_OPEN_DOCS:
            oldest = next(iter(self._qtpdf_docs.keys()))
            if self._qtpdf_in_flight is not None and self._qtpdf_active_doc_key == oldest:
                break
            self._close_qtpdf_entry(oldest)
        opened = _open_qtpdf_from_bytes(self, pdf_bytes)
        if opened is None:
            return None
        self._qtpdf_docs[doc_key] = opened
        return opened[0]

    def _can_use_qtpdf_vp(self, req: ViewportRenderRequest) -> bool:
        if self._qtpdf_renderer is None or req.pdf_bytes is None:
            return False
        geom = _compute_viewport_geometry(req)
        if geom is None:
            return False
        _rect, _scale, _cx, _cy, _cw, _ch, scaled_w, scaled_h = geom
        return scaled_w <= _QTPDF_MAX_SCALED_SIDE and scaled_h <= _QTPDF_MAX_SCALED_SIDE

    def _dispatch_next_qtpdf(self) -> None:
        if self._shut_down or self._qtpdf_renderer is None or self._qtpdf_in_flight is not None:
            return
        self._flush_deferred_evicts()

        # Priority 0: INTERACTIVE_VP ALWAYS preempts speculative & background L1 work
        if self._qtpdf_pending_vp is not None:
            req = self._qtpdf_pending_vp
            self._qtpdf_pending_vp = None
            geom = _compute_viewport_geometry(req)
            if geom is None:
                self._dispatch_next_qtpdf()
                return
            actual_rect, _scale, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h = geom
            if (
                req.pdf_bytes is None
                or scaled_w > _QTPDF_MAX_SCALED_SIDE
                or scaled_h > _QTPDF_MAX_SCALED_SIDE
            ):
                self._submit_fallback_vp(req)
                self._dispatch_next_qtpdf()
                return
            qdoc = self._get_or_open_qtpdf_doc(req.doc_key, req.pdf_bytes)
            if qdoc is None or not (0 <= req.source_page_index < qdoc.pageCount()):  # type: ignore[attr-defined]
                self._submit_fallback_vp(req)
                self._dispatch_next_qtpdf()
                return
            if self._qtpdf_active_doc_key != req.doc_key:
                self._qtpdf_renderer.setDocument(qdoc)  # type: ignore[attr-defined]
                self._qtpdf_active_doc_key = req.doc_key
            opts = _build_qtpdf_viewport_options(
                req, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h
            )
            t0 = time.perf_counter()
            req_id = int(
                self._qtpdf_renderer.requestPage(  # type: ignore[attr-defined]
                    req.source_page_index, QSize(clip_w, clip_h), opts
                )
            )
            self._qtpdf_in_flight = (req_id, "vp", req, actual_rect, t0)
            return

        # Priority 1..3: CTRL_PREBAKE > HOVER_FOVEA > SETTLE_LOOKAHEAD
        while self._qtpdf_spec_queue:
            best_idx = min(
                range(len(self._qtpdf_spec_queue)),
                key=lambda idx: (int(self._qtpdf_spec_queue[idx].priority), idx),
            )
            spec_req = self._qtpdf_spec_queue.pop(best_idx)
            geom = _compute_viewport_geometry(spec_req)
            if geom is None:
                continue
            actual_rect, _scale, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h = geom
            if (
                spec_req.pdf_bytes is None
                or scaled_w > _QTPDF_MAX_SCALED_SIDE
                or scaled_h > _QTPDF_MAX_SCALED_SIDE
            ):
                self._submit_fallback_spec(spec_req)
                continue
            qdoc = self._get_or_open_qtpdf_doc(spec_req.doc_key, spec_req.pdf_bytes)
            if qdoc is None or not (0 <= spec_req.source_page_index < qdoc.pageCount()):  # type: ignore[attr-defined]
                self._submit_fallback_spec(spec_req)
                continue
            if self._qtpdf_active_doc_key != spec_req.doc_key:
                self._qtpdf_renderer.setDocument(qdoc)  # type: ignore[attr-defined]
                self._qtpdf_active_doc_key = spec_req.doc_key
            opts = _build_qtpdf_viewport_options(
                spec_req, clip_x, clip_y, clip_w, clip_h, scaled_w, scaled_h
            )
            t0 = time.perf_counter()
            req_id = int(
                self._qtpdf_renderer.requestPage(  # type: ignore[attr-defined]
                    spec_req.source_page_index, QSize(clip_w, clip_h), opts
                )
            )
            self._qtpdf_in_flight = (req_id, "spec", spec_req, actual_rect, t0)
            return

        # Priority 4: L1_HIRES full-page background mipmap
        if self._qtpdf_pending_full is not None:
            full_req = self._qtpdf_pending_full
            self._qtpdf_pending_full = None
            if full_req.pdf_bytes is None:
                self._submit_fallback_full(full_req)
                return
            qdoc = self._get_or_open_qtpdf_doc(full_req.doc_key, full_req.pdf_bytes)
            if qdoc is None or not (0 <= full_req.source_page_index < qdoc.pageCount()):  # type: ignore[attr-defined]
                self._submit_fallback_full(full_req)
                return
            if self._qtpdf_active_doc_key != full_req.doc_key:
                self._qtpdf_renderer.setDocument(qdoc)  # type: ignore[attr-defined]
                self._qtpdf_active_doc_key = full_req.doc_key
            actual_scale, pw, ph = _compute_full_page_geometry(full_req)
            opts = _build_qtpdf_full_options(full_req.rotation_delta)
            t0 = time.perf_counter()
            req_id = int(
                self._qtpdf_renderer.requestPage(  # type: ignore[attr-defined]
                    full_req.source_page_index, QSize(pw, ph), opts
                )
            )
            self._qtpdf_in_flight = (req_id, "full", full_req, actual_scale, t0)

    def _on_qtpdf_page_rendered(
        self,
        _page_num: int,
        _image_size: QSize,
        img: QImage,
        _options: object,
        request_id: int,
    ) -> None:
        in_flight = self._qtpdf_in_flight
        if in_flight is None or in_flight[0] != int(request_id):
            return
        self._qtpdf_in_flight = None
        _rid, kind, req, meta, t0 = in_flight
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if self._shut_down:
            self._flush_deferred_evicts()
            return

        doc_key = req.doc_key
        if doc_key in self._qtpdf_deferred_evict:
            self._flush_deferred_evicts()
            self._dispatch_next_qtpdf()
            return

        if isinstance(img, QImage) and not img.isNull():
            rgb32 = _composite_on_white_rgb32(img)
            if kind == "vp" and isinstance(req, ViewportRenderRequest):
                if req.draft:
                    self.viewport_draft_ready.emit(
                        req.generation,
                        req.doc_key,
                        req.source_page_index,
                        req.zoom,
                        meta,
                        rgb32,
                    )
                    # Auto-chain Pass 2 (100% native AA) if no newer zoom superseded this draft
                    if self._qtpdf_pending_vp is None:
                        aa_clip = (
                            req.aa_clip_scene_rect
                            if req.aa_clip_scene_rect is not None
                            else req.clip_scene_rect
                        )
                        self._qtpdf_pending_vp = ViewportRenderRequest(
                            generation=req.generation,
                            doc_key=req.doc_key,
                            pdf_bytes=req.pdf_bytes,
                            doc_path=req.doc_path,
                            source_page_index=req.source_page_index,
                            rotation_delta=req.rotation_delta,
                            page_width_pt=req.page_width_pt,
                            page_height_pt=req.page_height_pt,
                            zoom=req.zoom,
                            dpr=req.dpr,
                            clip_scene_rect=aa_clip,
                            draft=False,
                        )
                else:
                    self._record_render_ms(req.doc_key, req.source_page_index, elapsed_ms)
                    self.viewport_ready.emit(
                        req.generation,
                        req.doc_key,
                        req.source_page_index,
                        req.zoom,
                        meta,
                        rgb32,
                    )
            elif kind == "spec" and isinstance(req, ViewportRenderRequest):
                # Speculative pre-bakes never touch _page_render_ms EMA or trigger 2-pass draft
                self.speculative_ready.emit(
                    req.generation,
                    req.doc_key,
                    req.source_page_index,
                    req.zoom,
                    meta,
                    rgb32,
                    req.cache_bucket,
                )
            elif kind == "full" and isinstance(req, FullPageRenderRequest):
                self.full_page_ready.emit(
                    req.generation,
                    req.doc_key,
                    req.source_page_index,
                    float(meta),  # type: ignore[arg-type]
                    rgb32,
                )

        self._dispatch_next_qtpdf()

    def _submit_fallback_vp(self, req: ViewportRenderRequest) -> None:
        self._ensure_fallback_thread()
        with self._lock:
            self._state["pending"] = req
            if self._state["busy"]:
                return
            self._state["busy"] = True
        self._trigger_worker.emit()

    def _submit_fallback_spec(self, req: ViewportRenderRequest) -> None:
        self._ensure_fallback_thread()
        with self._lock:
            pending_spec: list[ViewportRenderRequest] = self._state["pending_spec"]  # type: ignore[assignment]
            self._enqueue_spec_item(pending_spec, req)
            if self._state["busy"]:
                return
            self._state["busy"] = True
        self._trigger_worker.emit()

    def _submit_fallback_full(self, req: FullPageRenderRequest) -> None:
        self._ensure_fallback_thread()
        with self._lock:
            self._state["pending_full"] = req
            if self._state["busy"]:
                return
            self._state["busy"] = True
        self._trigger_worker.emit()

    def cancel_pending_viewport(self) -> None:
        """Drop any queued (not yet started) viewport render superseded by a cache/L1 hit."""
        self._qtpdf_pending_vp = None
        with self._lock:
            self._state["pending"] = None

    def cancel_speculative(self, min_priority: int = RenderPriority.CTRL_PREBAKE) -> None:
        """Drop queued speculative jobs at or below urgency ``min_priority``."""
        cutoff = int(min_priority)
        self._qtpdf_spec_queue = [
            r for r in self._qtpdf_spec_queue if int(r.priority) < cutoff
        ]
        with self._lock:
            pending_spec: list[ViewportRenderRequest] = self._state["pending_spec"]  # type: ignore[assignment]
            self._state["pending_spec"] = [
                r for r in pending_spec if int(r.priority) < cutoff
            ]

    def submit(self, req: ViewportRenderRequest) -> None:
        """Submit an interactive viewport render, preempting queued speculative pre-bakes."""
        if self._shut_down:
            return
        self.cancel_speculative()
        if self._can_use_qtpdf_vp(req):
            self._qtpdf_pending_vp = req
            self._dispatch_next_qtpdf()
            return
        self._submit_fallback_vp(req)

    def submit_speculative(self, req: ViewportRenderRequest) -> None:
        """Submit a background speculative fovea/lookahead AA render into the priority queue."""
        if self._shut_down:
            return
        norm_prio = max(int(RenderPriority.CTRL_PREBAKE), int(req.priority))
        norm_req = replace(
            req,
            draft=False,
            aa_clip_scene_rect=None,
            speculative=True,
            priority=norm_prio,
        )
        if self._can_use_qtpdf_vp(norm_req):
            self._enqueue_spec_item(self._qtpdf_spec_queue, norm_req)
            self._dispatch_next_qtpdf()
            return
        self._submit_fallback_spec(norm_req)

    def submit_full_page(self, req: FullPageRenderRequest) -> None:
        """Submit a background full-page Hi-Res (L1 mipmap) render request."""
        if self._shut_down:
            return
        if self._qtpdf_renderer is not None and req.pdf_bytes is not None:
            self._qtpdf_pending_full = req
            self._dispatch_next_qtpdf()
            return
        self._submit_fallback_full(req)

    def invalidate_doc(self, doc_key: str) -> None:
        """Evict cached PDFium/PyMuPDF handles for ``doc_key``."""
        if self._shut_down:
            return
        for k in [key for key in self._page_render_ms if key[0] == doc_key]:
            self._page_render_ms.pop(k, None)
        if self._qtpdf_pending_vp is not None and self._qtpdf_pending_vp.doc_key == doc_key:
            self._qtpdf_pending_vp = None
        self._qtpdf_spec_queue = [r for r in self._qtpdf_spec_queue if r.doc_key != doc_key]
        if self._qtpdf_pending_full is not None and self._qtpdf_pending_full.doc_key == doc_key:
            self._qtpdf_pending_full = None
        with self._lock:
            pending_spec: list[ViewportRenderRequest] = self._state["pending_spec"]  # type: ignore[assignment]
            self._state["pending_spec"] = [r for r in pending_spec if r.doc_key != doc_key]
        if self._qtpdf_in_flight is not None and self._qtpdf_in_flight[2].doc_key == doc_key:
            self._qtpdf_deferred_evict.add(doc_key)
        else:
            self._close_qtpdf_entry(doc_key)
        if self._thread.isRunning():
            self._invalidate_signal.emit(doc_key)

    def shutdown(self) -> None:
        """Cleanly close all QtPdf and fallback worker handles and join the QThread."""
        if self._shut_down:
            return
        self._shut_down = True
        self._qtpdf_pending_vp = None
        self._qtpdf_spec_queue.clear()
        self._qtpdf_pending_full = None
        self._qtpdf_in_flight = None
        self._qtpdf_deferred_evict.clear()
        if self._qtpdf_renderer is not None:
            with contextlib.suppress(Exception):
                self._qtpdf_renderer.pageRendered.disconnect(self._on_qtpdf_page_rendered)  # type: ignore[attr-defined]
            with contextlib.suppress(Exception):
                self._qtpdf_renderer.setDocument(None)  # type: ignore[attr-defined]
            self._qtpdf_active_doc_key = None
        for key in list(self._qtpdf_docs.keys()):
            self._close_qtpdf_entry(key)
        with self._lock:
            self._state["pending"] = None
            self._state["pending_spec"] = []
            self._state["pending_full"] = None
        if self._thread.isRunning():
            self._close_all_signal.emit()
            self._thread.quit()
            self._thread.wait(2000)
