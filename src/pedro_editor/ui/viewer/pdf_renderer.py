"""High-speed async PDF viewport renderer backed by QtPdf (Google PDFium) in a QThread."""

from __future__ import annotations

import contextlib
import math
import threading
from dataclasses import dataclass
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
from PySide6.QtGui import QImage

try:
    from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

    HAS_QTPDF = True
except Exception:  # pragma: no cover - fallback if QtPdf is missing
    QPdfDocument = None  # type: ignore[assignment,misc]
    QPdfDocumentRenderOptions = None  # type: ignore[assignment,misc]
    HAS_QTPDF = False

MAX_VIEWPORT_BITMAP_SIDE = 3072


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
    max_dim: int = 6144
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


class _PdfViewportWorker(QObject):
    """Worker running in a dedicated QThread using latest-wins coalescing."""

    rendered = Signal(int, str, int, float, object, object)
    full_page_rendered = Signal(int, str, int, float, object)

    def __init__(
        self,
        lock: threading.Lock,
        state: dict[str, object],
    ) -> None:
        super().__init__()
        self._lock = lock
        self._state = state
        # Keep QByteArray + QBuffer alive alongside QPdfDocument (zero Windows file locks!)
        self._docs: dict[str, tuple[object, QByteArray, QBuffer]] = {}
        self._mupdf_docs: dict[str, tuple[pymupdf.Document, dict[int, object]]] = {}

    def invalidate(self, doc_key: str) -> None:
        entry = self._docs.pop(doc_key, None)
        if entry is not None:
            qdoc, buf, _ba = entry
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
            full_req: FullPageRenderRequest | None = None
            with self._lock:
                # Viewport HD requests always preempt background full-page pre-baking
                pending_vp: ViewportRenderRequest | None = self._state.get("pending")  # type: ignore[assignment]
                if pending_vp is not None:
                    req = pending_vp
                    self._state["pending"] = None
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
            return existing[0]
        if len(self._docs) >= 3:
            oldest = next(iter(self._docs.keys()))
            self.invalidate(oldest)
        qdoc = QPdfDocument(self)
        ba = QByteArray(pdf_bytes)
        buf = QBuffer(ba, self)
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        err = qdoc.load(buf)
        if err != QPdfDocument.Error.None_:
            buf.close()
            return None
        self._docs[doc_key] = (qdoc, ba, buf)
        return qdoc

    def _render_one(self, req: ViewportRenderRequest) -> tuple[QRectF, QImage] | None:
        page_bounds = QRectF(0.0, 0.0, max(1.0, req.page_width_pt), max(1.0, req.page_height_pt))
        clip = req.clip_scene_rect.intersected(page_bounds)
        if clip.isEmpty() or clip.width() < 0.25 or clip.height() < 0.25:
            return None

        eff_scale = max(0.05, float(req.zoom) * max(1.0, float(req.dpr)))
        est_w = clip.width() * eff_scale
        est_h = clip.height() * eff_scale
        max_est = max(est_w, est_h, 1.0)
        if max_est > MAX_VIEWPORT_BITMAP_SIDE:
            eff_scale *= MAX_VIEWPORT_BITMAP_SIDE / max_est

        clip_x = max(0, round(clip.left() * eff_scale))
        clip_y = max(0, round(clip.top() * eff_scale))
        clip_w = max(1, round(clip.width() * eff_scale))
        clip_h = max(1, round(clip.height() * eff_scale))
        actual_rect = QRectF(
            clip_x / eff_scale,
            clip_y / eff_scale,
            clip_w / eff_scale,
            clip_h / eff_scale,
        )

        # Primary engine: native C++ Google PDFium (outside Python GIL, ~50x faster on CAD!)
        if HAS_QTPDF and req.pdf_bytes is not None:
            qdoc = self._get_or_open_qtpdf(req.doc_key, req.pdf_bytes)
            if qdoc is not None:
                scaled_w = max(clip_x + clip_w, round(req.page_width_pt * eff_scale))
                scaled_h = max(clip_y + clip_h, round(req.page_height_pt * eff_scale))
                if scaled_w <= 300_000 and scaled_h <= 300_000:
                    opts = QPdfDocumentRenderOptions()
                    opts.setRotation(_qtpdf_rotation(req.rotation_delta))  # type: ignore[arg-type]
                    opts.setRenderFlags(
                        QPdfDocumentRenderOptions.RenderFlag.Annotations
                        | QPdfDocumentRenderOptions.RenderFlag.OptimizedForLcd
                    )
                    opts.setScaledSize(QSize(scaled_w, scaled_h))
                    opts.setScaledClipRect(QRect(clip_x, clip_y, clip_w, clip_h))
                    img = qdoc.render(  # type: ignore[attr-defined]
                        req.source_page_index, QSize(clip_w, clip_h), opts
                    )
                    if isinstance(img, QImage) and not img.isNull():
                        if img.format() != QImage.Format.Format_RGB32:
                            img = img.convertToFormat(QImage.Format.Format_RGB32)
                        return (actual_rect, img)

        # Fallback: PyMuPDF DisplayList (for >128MB files or if QtPdf cannot load)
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
        w_pt = max(1.0, float(req.page_width_pt))
        h_pt = max(1.0, float(req.page_height_pt))
        scale = min(
            req.max_dim / max(w_pt, h_pt),
            math.sqrt(max(1, req.max_pixels) / (w_pt * h_pt)),
        )
        scale = max(0.25, min(8.0, scale))
        pw = max(1, round(w_pt * scale))
        ph = max(1, round(h_pt * scale))
        actual_scale = pw / w_pt

        # Primary engine: native C++ Google PDFium
        if HAS_QTPDF and req.pdf_bytes is not None:
            qdoc = self._get_or_open_qtpdf(req.doc_key, req.pdf_bytes)
            if qdoc is not None:
                opts = QPdfDocumentRenderOptions()
                opts.setRotation(_qtpdf_rotation(req.rotation_delta))  # type: ignore[arg-type]
                opts.setRenderFlags(
                    QPdfDocumentRenderOptions.RenderFlag.Annotations
                    | QPdfDocumentRenderOptions.RenderFlag.OptimizedForLcd
                )
                img = qdoc.render(req.source_page_index, QSize(pw, ph), opts)  # type: ignore[attr-defined]
                if isinstance(img, QImage) and not img.isNull():
                    if img.format() != QImage.Format.Format_RGB32:
                        img = img.convertToFormat(QImage.Format.Format_RGB32)
                    return (actual_scale, img)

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
    """Thread-safe latest-wins async PDF viewport renderer for silky 60fps zoom."""

    viewport_ready = Signal(int, str, int, float, object, object)
    full_page_ready = Signal(int, str, int, float, object)
    _trigger_worker = Signal()
    _invalidate_signal = Signal(str)
    _close_all_signal = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._state: dict[str, object] = {"pending": None, "pending_full": None, "busy": False}
        self._thread = QThread(self)
        self._worker = _PdfViewportWorker(self._lock, self._state)
        self._worker.moveToThread(self._thread)
        self._trigger_worker.connect(
            self._worker.process_pending, Qt.ConnectionType.QueuedConnection
        )
        self._invalidate_signal.connect(self._worker.invalidate, Qt.ConnectionType.QueuedConnection)
        self._close_all_signal.connect(self._worker.close_all, Qt.ConnectionType.QueuedConnection)
        self._worker.rendered.connect(self.viewport_ready.emit, Qt.ConnectionType.QueuedConnection)
        self._worker.full_page_rendered.connect(
            self.full_page_ready.emit, Qt.ConnectionType.QueuedConnection
        )
        self._thread.start()
        self._shut_down = False

    def submit(self, req: ViewportRenderRequest) -> None:
        """Submit a viewport render request using latest-wins coalescing."""
        if self._shut_down:
            return
        with self._lock:
            self._state["pending"] = req
            if self._state["busy"]:
                return
            self._state["busy"] = True
        self._trigger_worker.emit()

    def submit_full_page(self, req: FullPageRenderRequest) -> None:
        """Submit a background full-page Hi-Res (L1 mipmap) render request."""
        if self._shut_down:
            return
        with self._lock:
            self._state["pending_full"] = req
            if self._state["busy"]:
                return
            self._state["busy"] = True
        self._trigger_worker.emit()

    def invalidate_doc(self, doc_key: str) -> None:
        """Evict cached PDFium/PyMuPDF handles for ``doc_key``."""
        if not self._shut_down:
            self._invalidate_signal.emit(doc_key)

    def shutdown(self) -> None:
        """Cleanly close all worker handles and join the background QThread."""
        if self._shut_down:
            return
        self._shut_down = True
        with self._lock:
            self._state["pending"] = None
            self._state["pending_full"] = None
        if self._thread.isRunning():
            self._close_all_signal.emit()
            self._thread.quit()
            self._thread.wait(2000)
