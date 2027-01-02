"""Interactive tiled graphics canvas for A1/A0 PDF viewing, measuring, and stamping."""

from __future__ import annotations

import math
import random
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

import pymupdf
from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QCursor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QResizeEvent,
    QTextCharFormat,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsTextItem,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QWidget,
)

from pedro_editor.core.annotations import (
    AnnotationKind,
    AnnotationSpec,
    build_revision_cloud_points,
    instantiate_custom_shape_points,
    regular_polygon_points,
)
from pedro_editor.core.custom_shapes import CustomShapeDefinition
from pedro_editor.core.freehand import (
    PaintStroke,
    SprayDot,
    StrokeSample,
    erase_strokes_along_segment,
    stroke_bounding_box,
)
from pedro_editor.core.measure import (
    LineStyle,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.core.native_objects import (
    NativeObjectEdit,
    NativeObjectKind,
    NativePdfObject,
)
from pedro_editor.core.redaction import RedactionBox
from pedro_editor.core.stamps import StampSpec
from pedro_editor.ui.viewer.brush_engine import (
    generate_spray_dots,
    render_paint_stroke,
    render_strokes_to_png,
    ui_size_to_pt,
)
from pedro_editor.ui.viewer.pdf_renderer import (
    MAX_VIEWPORT_BITMAP_SIDE,
    AsyncPdfViewportRenderer,
    FullPageRenderRequest,
    RenderPriority,
    ViewportRenderRequest,
)
from pedro_editor.ui.viewer.tile_cache import PdfTileCache
from pedro_editor.ui.viewer.transform_handles import (
    GridSnapMode,
    InteractionCallbacks,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableRedactionItem,
    TransformableStampItem,
    snap_point_to_angle_step,
)

MIN_ZOOM = 0.05
MAX_ZOOM = 64.0
ZOOM_STEP = 1.25
TILE_ZOOM_TIERS: tuple[float, ...] = (
    0.25,
    0.35,
    0.5,
    0.7,
    1.0,
    1.4,
    2.0,
    2.8,
    4.0,
    5.6,
    8.0,
    11.3,
    16.0,
    22.6,
    32.0,
    45.3,
    64.0,
)
_MAX_TILE_PIXMAPS = 128
_MAX_HD_CACHE_ENTRIES = 24
_MAX_HD_CACHE_BYTES = 160 * 1024 * 1024
_MAX_FOVEA_CACHE_ENTRIES = 24
_MAX_FOVEA_CACHE_BYTES = 96 * 1024 * 1024
_HD_SETTLED_OVERSCAN = 0.11
_HD_PROACTIVE_DRAFT_JUMP_RATIO = 1.6
_HD_CACHE_ZOOM_MIN_RATIO = 0.92
_HD_CACHE_ZOOM_MAX_RATIO = 2.25
_FOVEA_PAINT_MIN_RATIO = 0.50
_FOVEA_PAINT_MAX_RATIO = 2.35
_DRAFT_SUPPRESS_RES_RATIO = 0.45
_DRAFT_SUPPRESS_EMA_MS = 45.0
_MAX_PAINT_STACK_LAYERS = 5
_MAX_PDF_BYTES_CACHE_SIZE = 64 * 1024 * 1024
_PDF_BYTES_CACHE_LOCK = threading.Lock()
_PDF_BYTES_CACHE: OrderedDict[str, bytes] = OrderedDict()
_MAX_CACHED_PDF_DOCS = 4


def _get_cached_pdf_bytes(doc_key: str, doc_path: Path | None) -> bytes | None:
    if doc_path is None:
        return None
    with _PDF_BYTES_CACHE_LOCK:
        cached = _PDF_BYTES_CACHE.get(doc_key)
        if cached is not None:
            _PDF_BYTES_CACHE.move_to_end(doc_key)
            return cached
    try:
        size = doc_path.stat().st_size
        if size <= 0 or size > _MAX_PDF_BYTES_CACHE_SIZE:
            return None
        data = doc_path.read_bytes()
    except OSError:
        return None
    with _PDF_BYTES_CACHE_LOCK:
        _PDF_BYTES_CACHE[doc_key] = data
        _PDF_BYTES_CACHE.move_to_end(doc_key)
        while len(_PDF_BYTES_CACHE) > _MAX_CACHED_PDF_DOCS:
            _PDF_BYTES_CACHE.popitem(last=False)
    return data


def evict_async_pdf_cache(doc_key: str) -> None:
    """Release any in-memory PDF bytes cached for async tile rendering."""
    with _PDF_BYTES_CACHE_LOCK:
        _PDF_BYTES_CACHE.pop(doc_key, None)


def select_tile_zoom_tier(zoom: float) -> float:
    """Return the smallest geometric mipmap zoom tier ``>= zoom`` for crisp low-churn caching."""
    clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
    for tier in TILE_ZOOM_TIERS:
        if clamped <= tier * 1.02:
            return tier
    return TILE_ZOOM_TIERS[-1]


class ViewerMode(StrEnum):
    """Active interaction mode of :class:`PdfCanvasView`."""

    SELECT = "select"
    PAN = "pan"
    CALIBRATE = "calibrate"
    DISTANCE = "distance"
    POLYLINE = "polyline"
    AREA = "area"
    ANGLE = "angle"
    STAMP = "stamp"
    TEXT = "text"
    TYPEWRITER = "typewriter"
    CALLOUT = "callout"
    ARROW = "arrow"
    LINE = "line"
    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKETHROUGH = "strikethrough"
    PENCIL = "pencil"
    PEN = "pen"
    FINELINER = "fineliner"
    BRUSH = "brush"
    CRAYON = "crayon"
    WATERCOLOR = "watercolor"
    MARKER = "marker"
    SPRAY = "spray"
    ERASER = "eraser"
    POLYLINE_SHAPE = "polyline_shape"
    POLYGON_FREE = "polygon_free"
    RECT = "rect"
    SQUARE = "square"
    ELLIPSE = "ellipse"
    CIRCLE = "circle"
    REGULAR_POLYGON = "regular_polygon"
    CLOUD = "cloud"
    CUSTOM_SHAPE = "custom_shape"
    NOTE = "note"
    REDACT = "redact"
    DETECT_TEXT_AREA = "detect_text_area"
    DETECT_OBJECTS_AREA = "detect_objects_area"


def quantize_zoom(zoom: float) -> float:
    """Quantize zoom factor to coarse steps to avoid tile-cache thrashing during micro-zoom."""
    clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
    stepped = round(clamped * 20.0) / 20.0
    return max(MIN_ZOOM, min(MAX_ZOOM, stepped))


def extract_dropped_pdf(urls: list[object]) -> Path | None:
    """Return the first local ``.pdf`` path from a Qt drag/drop URL list, if any."""
    for url in urls:
        is_local = getattr(url, "isLocalFile", None)
        to_local = getattr(url, "toLocalFile", None)
        if callable(is_local) and callable(to_local) and is_local():
            candidate = Path(str(to_local()))
            if candidate.suffix.lower() == ".pdf":
                return candidate
    return None


def snap_highlight_rects_to_page_text(
    page: pymupdf.Page,
    p0: Point2D,
    p1: Point2D,
) -> list[tuple[float, float, float, float]]:
    """Return merged ``(x, y, w, h)`` rectangles for PDF text lines covered by ``p0..p1``."""
    sel = pymupdf.Rect(
        min(p0.x, p1.x),
        min(p0.y, p1.y) - 2.0,
        max(p0.x, p1.x),
        max(p0.y, p1.y) + 2.0,
    )
    words = page.get_text("words") or []
    grouped: dict[tuple[int, int], list[float]] = {}
    for word in words:
        if len(word) < 8:
            continue
        x0, y0, x1, y1, _txt, block_no, line_no, _word_no = word[:8]
        w_rect = pymupdf.Rect(float(x0), float(y0), float(x1), float(y1))
        if not w_rect.intersects(sel):
            continue
        key = (int(block_no), int(line_no))
        if key not in grouped:
            grouped[key] = [float(x0), float(y0), float(x1), float(y1)]
        else:
            b = grouped[key]
            b[0] = min(b[0], float(x0))
            b[1] = min(b[1], float(y0))
            b[2] = max(b[2], float(x1))
            b[3] = max(b[3], float(y1))
    return [
        (b[0], b[1], max(1.0, b[2] - b[0]), max(1.0, b[3] - b[1]))
        for b in grouped.values()
    ]


class _TileSignals(QObject):
    ready = Signal(int, int, int, int, object)


class _AsyncTileWorker(QRunnable):
    """Background worker rasterizing one PDF tile without holding OS file locks."""

    def __init__(
        self,
        doc_path: Path | None,
        pdf_bytes: bytes | None,
        source_page_index: int,
        page_rotation: int,
        zoom_milli: int,
        col: int,
        row: int,
        tile_size: int,
        generation: int,
        signals: _TileSignals,
    ) -> None:
        super().__init__()
        self._doc_path = doc_path
        self._pdf_bytes = pdf_bytes
        self._source_page_index = source_page_index
        self._page_rotation = page_rotation
        self._zoom_milli = zoom_milli
        self._col = col
        self._row = row
        self._tile_size = tile_size
        self._generation = generation
        self._signals = signals

    def run(self) -> None:
        actual_zoom = self._zoom_milli / 1000.0
        try:
            if self._pdf_bytes is not None:
                doc_ctx = pymupdf.open(stream=self._pdf_bytes, filetype="pdf")
            elif self._doc_path is not None:
                doc_ctx = pymupdf.open(self._doc_path)
            else:
                return
            with doc_ctx as doc:
                if not (0 <= self._source_page_index < doc.page_count):
                    return
                page = doc[self._source_page_index]
                page.set_rotation(self._page_rotation)
                pr = page.rect
                x0 = pr.x0 + (self._col * self._tile_size) / actual_zoom
                y0 = pr.y0 + (self._row * self._tile_size) / actual_zoom
                x1 = pr.x0 + ((self._col + 1) * self._tile_size) / actual_zoom
                y1 = pr.y0 + ((self._row + 1) * self._tile_size) / actual_zoom
                clip = pymupdf.Rect(x0, y0, x1, y1) & pr
                if clip.is_empty:
                    return
                pix = page.get_pixmap(
                    matrix=pymupdf.Matrix(actual_zoom, actual_zoom),
                    clip=clip,
                    alpha=False,
                )
                img = QImage(
                    pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888
                ).copy()
            self._signals.ready.emit(self._generation, self._zoom_milli, self._col, self._row, img)
        except Exception:
            return


class _PaintLayerItem(QGraphicsItem):
    """Resolution-independent vector MS Paint layer rendered directly at active zoom."""

    def __init__(self, page_w: float, page_h: float) -> None:
        super().__init__()
        self._page_rect = QRectF(0.0, 0.0, max(1.0, float(page_w)), max(1.0, float(page_h)))
        self._strokes: list[PaintStroke] = []
        self._active_stroke: PaintStroke | None = None
        self._legacy_raster: QImage | None = None
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(12.0)

    def set_strokes(
        self,
        strokes: Sequence[PaintStroke],
        *,
        active: PaintStroke | None = None,
        dirty_rect: QRectF | None = None,
    ) -> None:
        self._strokes = list(strokes)
        self._active_stroke = active
        if dirty_rect is not None and not dirty_rect.isEmpty():
            self.update(dirty_rect)
        else:
            self.update()

    def set_legacy_raster(self, image: QImage | None) -> None:
        self._legacy_raster = image
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._page_rect

    def shape(self) -> QPainterPath:  # noqa: N802
        """Return an empty hit path so the paint layer never swallows overlay hit-tests."""
        return QPainterPath()

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        _ = widget
        exposed = option.exposedRect.intersected(self._page_rect)
        if exposed.isEmpty():
            return
        if self._legacy_raster is not None and not self._legacy_raster.isNull():
            painter.drawImage(self._page_rect, self._legacy_raster)

        painter.save()
        painter.setClipRect(self._page_rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ex0, ey0, ex1, ey1 = exposed.left(), exposed.top(), exposed.right(), exposed.bottom()
        for stroke in self._strokes:
            sx0, sy0, sx1, sy1 = stroke_bounding_box(stroke)
            if sx1 < ex0 or sx0 > ex1 or sy1 < ey0 or sy0 > ey1:
                continue
            render_paint_stroke(painter, stroke)
        if self._active_stroke is not None:
            render_paint_stroke(painter, self._active_stroke)
        painter.restore()


class TiledPageItem(QGraphicsItem):
    """PDF page item backed by overview + two-layer async PDFium HD viewport rendering."""

    def __init__(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        cache: PdfTileCache,
        *,
        doc_path: Path | None = None,
        source_page_index: int | None = None,
        page_rotation: int = 0,
        page_rotation_delta: int = 0,
        viewport_renderer: AsyncPdfViewportRenderer | None = None,
    ) -> None:
        super().__init__()
        self._page = page
        self._doc_key = doc_key
        self._page_index = page_index
        self._cache = cache
        self._doc_path = doc_path
        self._pdf_bytes = _get_cached_pdf_bytes(doc_key, doc_path)
        self._source_page_index = source_page_index if source_page_index is not None else page_index
        self._page_rotation = page_rotation
        self._page_rotation_delta = page_rotation_delta
        self._page_rect = pymupdf.Rect(page.rect)
        self._renderer = viewport_renderer
        overview_img = cache.get_overview_image(page, doc_key, page_index, max_dim=1400)
        if not overview_img.isNull() and overview_img.format() != QImage.Format.Format_RGB32:
            overview_img = overview_img.convertToFormat(QImage.Format.Format_RGB32)
        self._base_pixmap: QPixmap = QPixmap.fromImage(overview_img)
        self._base_scale: float = (
            self._base_pixmap.width() / max(1.0, float(self._page_rect.width))
            if not self._base_pixmap.isNull()
            else 0.0
        )
        # Tier L1: async full-page Hi-Res mipmap (up to 10240 px, <= 28M px) -> 0 ms reload!
        self._hires_pixmap: QPixmap | None = None
        self._hires_scale: float = 0.0
        self._hires_generation: int = 0
        self._deferred_hires: tuple[int, float, QImage] | None = None
        self._tile_pixmaps: OrderedDict[tuple[int, int, int], QPixmap] = OrderedDict()
        # Tier L2: HD viewport buffer + byte-budgeted LRU cache + live-stream & Pass-1 draft buffers
        self._hd_pixmap: QPixmap | None = None
        self._hd_rect: QRectF = QRectF()
        self._hd_zoom: float = 0.0
        self._stream_hd_pixmap: QPixmap | None = None
        self._stream_hd_rect: QRectF = QRectF()
        self._stream_hd_zoom: float = 0.0
        self._stream_hd_gen: int = 0
        self._draft_hd_pixmap: QPixmap | None = None
        self._draft_hd_rect: QRectF = QRectF()
        self._draft_hd_zoom: float = 0.0
        self._draft_hd_gen: int = 0
        self._inflight_hd_spec: tuple[float, QRectF] | None = None
        self._hd_cache: OrderedDict[tuple[int, int, int], tuple[float, QRectF, QPixmap, int]] = (
            OrderedDict()
        )
        self._hd_cache_bytes: int = 0
        self._fovea_cache: OrderedDict[
            tuple[int, int, int], tuple[float, QRectF, QPixmap, int]
        ] = OrderedDict()
        self._fovea_cache_bytes: int = 0
        self._pending_allow_draft: bool | None = None
        self._pending_burst_anchor: QPointF | None = None
        self._applied_generation: int = 0
        self._deferred_hd: tuple[int, float, QRectF, QImage] | None = None
        self._last_hd_swap_time: float = 0.0
        self._interactive_zooming = False
        self._last_crisp_tier: float | None = 1.0
        self._prefetch_tier: float | None = None
        self._generation = 1
        self._pending_keys: set[tuple[int, int, int]] = set()
        self._tile_signals = _TileSignals()
        self._tile_signals.ready.connect(self._on_async_tile_ready)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)
        self.setZValue(0.0)

    def hires_covers_zoom(self, zoom: float, dpr: float = 1.0) -> bool:
        """Return True when the pre-baked L1 Hi-Res page bitmap covers ``zoom * dpr``."""
        if self._hires_pixmap is None or self._hires_pixmap.isNull() or self._hires_scale <= 0.0:
            return False
        return float(zoom) * max(1.0, float(dpr)) <= self._hires_scale * 1.12

    def request_full_page_hires(self) -> None:
        """Kick off a one-shot background PDFium full-page Hi-Res render (Tier L1)."""
        if self._renderer is None:
            return
        if self._pdf_bytes is None and self._doc_path is None:
            return
        bounds = self.boundingRect()
        self._hires_generation += 1
        req = FullPageRenderRequest(
            generation=self._hires_generation,
            doc_key=self._doc_key,
            pdf_bytes=self._pdf_bytes,
            doc_path=self._doc_path,
            source_page_index=self._source_page_index,
            rotation_delta=self._page_rotation_delta,
            page_width_pt=float(bounds.width()),
            page_height_pt=float(bounds.height()),
        )
        self._renderer.submit_full_page(req)

    def _promote_hires(self, scale: float, img: QImage) -> None:
        self._hires_pixmap = QPixmap.fromImage(img)
        self._hires_scale = float(scale)
        self.update()

    def apply_full_page_hires(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        scale: float,
        img: QImage,
    ) -> None:
        """Accept background-rendered L1 full-page Hi-Res bitmap."""
        if (
            doc_key != self._doc_key
            or source_page_index != self._source_page_index
            or gen < self._hires_generation
            or img.isNull()
        ):
            return
        if self._interactive_zooming:
            self._deferred_hires = (gen, float(scale), img)
            return
        self._deferred_hires = None
        self._promote_hires(scale, img)

    @staticmethod
    def _pixmap_bytes(pm: QPixmap) -> int:
        if pm.isNull():
            return 0
        bpp = max(1, pm.depth() // 8)
        return int(pm.width()) * int(pm.height()) * bpp

    @staticmethod
    def _rect_contains_with_tol(outer: QRectF, inner: QRectF, zoom: float) -> bool:
        if inner.isEmpty() or outer.isEmpty():
            return False
        tol = min(0.5 / max(float(zoom), 0.1), inner.width() * 0.05, inner.height() * 0.05)
        check = inner.adjusted(tol, tol, -tol, -tol) if tol > 0.0 else inner
        return outer.contains(check)

    @staticmethod
    def _zoom_octave(zoom: float) -> int:
        return math.floor(math.log2(max(float(zoom), 0.05)))

    def _pop_pyramid_lru_hd_cache(self) -> None:
        """Evict oldest redundant octave entry first to preserve wide zoom-out pyramid rings."""
        octave_counts: dict[int, int] = {}
        for cz, _cr, _cpm, _cb in self._hd_cache.values():
            octv = self._zoom_octave(cz)
            octave_counts[octv] = octave_counts.get(octv, 0) + 1
        keys = list(self._hd_cache.keys())
        search_keys = keys[:-1] if len(keys) > 1 else keys
        evict_key: tuple[int, int, int] | None = None
        for k in search_keys:
            if octave_counts.get(self._zoom_octave(self._hd_cache[k][0]), 0) >= 2:
                evict_key = k
                break
        if evict_key is None:
            evict_key = keys[0]
        _ez, _er, _epm, ev_bytes = self._hd_cache.pop(evict_key)
        self._hd_cache_bytes = max(0, self._hd_cache_bytes - ev_bytes)

    def _store_hd_cache(self, zoom: float, rect: QRectF, pm: QPixmap) -> None:
        if pm.isNull() or rect.isEmpty():
            return
        z_f = float(zoom)
        key = (
            round(z_f * 100.0),
            round(rect.center().x() * max(0.25, z_f) / 256.0),
            round(rect.center().y() * max(0.25, z_f) / 256.0),
        )
        existing = self._hd_cache.get(key)
        if existing is not None:
            ex_z, ex_rect, ex_pm, ex_bytes = existing
            # Never replace a wider covering settled overscan bitmap with a narrower slice
            if (
                not ex_pm.isNull()
                and abs(ex_z - z_f) <= 0.01 * max(z_f, 0.01)
                and ex_rect.contains(rect)
                and (ex_rect.width() * ex_rect.height()) > (rect.width() * rect.height()) * 1.02
            ):
                self._hd_cache.move_to_end(key)
                return
            self._hd_cache_bytes = max(0, self._hd_cache_bytes - ex_bytes)
        nbytes = self._pixmap_bytes(pm)
        self._hd_cache[key] = (z_f, QRectF(rect), pm, nbytes)
        self._hd_cache_bytes += nbytes
        self._hd_cache.move_to_end(key)
        while len(self._hd_cache) > _MAX_HD_CACHE_ENTRIES or (
            self._hd_cache_bytes > _MAX_HD_CACHE_BYTES and len(self._hd_cache) > 1
        ):
            self._pop_pyramid_lru_hd_cache()

    def _store_fovea_cache(self, zoom: float, rect: QRectF, pm: QPixmap) -> None:
        if pm.isNull() or rect.isEmpty():
            return
        z_f = float(zoom)
        key = (
            round(z_f * 100.0),
            round(rect.center().x() * max(0.25, z_f) / 256.0),
            round(rect.center().y() * max(0.25, z_f) / 256.0),
        )
        existing = self._fovea_cache.get(key)
        if existing is not None:
            ex_z, ex_rect, ex_pm, ex_bytes = existing
            if (
                not ex_pm.isNull()
                and abs(ex_z - z_f) <= 0.01 * max(z_f, 0.01)
                and ex_rect.contains(rect)
                and (ex_rect.width() * ex_rect.height()) > (rect.width() * rect.height()) * 1.02
            ):
                self._fovea_cache.move_to_end(key)
                return
            self._fovea_cache_bytes = max(0, self._fovea_cache_bytes - ex_bytes)
        nbytes = self._pixmap_bytes(pm)
        self._fovea_cache[key] = (z_f, QRectF(rect), pm, nbytes)
        self._fovea_cache_bytes += nbytes
        self._fovea_cache.move_to_end(key)
        while len(self._fovea_cache) > _MAX_FOVEA_CACHE_ENTRIES or (
            self._fovea_cache_bytes > _MAX_FOVEA_CACHE_BYTES and len(self._fovea_cache) > 1
        ):
            _ev_key, (_ez, _er, _epm, ev_bytes) = self._fovea_cache.popitem(last=False)
            self._fovea_cache_bytes = max(0, self._fovea_cache_bytes - ev_bytes)

    def apply_speculative_patch(
        self,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: QRectF,
        img: QImage,
        cache_bucket: str = "fovea",
    ) -> bool:
        """Store a pre-baked speculative fovea or zoom-out ring without altering active HD state."""
        if (
            doc_key != self._doc_key
            or source_page_index != self._source_page_index
            or img.isNull()
            or rect.isEmpty()
        ):
            return False
        pm = QPixmap.fromImage(img)
        if pm.isNull():
            return False
        new_rect = QRectF(rect)
        z_f = float(zoom)
        if cache_bucket == "vp":
            self._store_hd_cache(z_f, new_rect, pm)
        else:
            self._store_fovea_cache(z_f, new_rect, pm)
        return True

    def _find_cached_hd(
        self, target_zoom: float, visible_rect: QRectF
    ) -> tuple[float, QRectF, QPixmap] | None:
        vis = visible_rect.intersected(self.boundingRect())
        if vis.isEmpty():
            return None
        t_zoom = max(MIN_ZOOM, float(target_zoom))
        best_cache: OrderedDict[tuple[int, int, int], tuple[float, QRectF, QPixmap, int]] | None = (
            None
        )
        best_key: tuple[int, int, int] | None = None
        best_entry: tuple[float, QRectF, QPixmap] | None = None
        best_score: tuple[int, float, int] = (9, float("inf"), 9)
        for cache_rank, cache in ((0, self._hd_cache), (1, self._fovea_cache)):
            for key in reversed(cache):
                c_zoom, c_rect, c_pm, _c_bytes = cache[key]
                if c_pm.isNull():
                    continue
                if not (
                    _HD_CACHE_ZOOM_MIN_RATIO * t_zoom
                    <= c_zoom
                    <= _HD_CACHE_ZOOM_MAX_RATIO * t_zoom
                ):
                    continue
                if not self._rect_contains_with_tol(c_rect, vis, t_zoom):
                    continue
                ratio = c_zoom / t_zoom
                # Tier 0: native/supersampled (>= 0.98x), closest to 1.0x wins;
                # Tier 1: slightly under-sampled (0.92x..0.98x).
                tier = 0 if ratio >= 0.98 else 1
                score = (tier, abs(math.log(max(ratio, 1e-3))), cache_rank)
                if score < best_score:
                    best_score = score
                    best_cache = cache
                    best_key = key
                    best_entry = (c_zoom, c_rect, c_pm)
        if best_cache is not None and best_key is not None and best_entry is not None:
            best_cache.move_to_end(best_key)
            return best_entry
        return None

    def is_region_cached(self, target_zoom: float, patch_rect: QRectF) -> bool:
        """Return True when ``_hd_cache`` or ``_fovea_cache`` already covers the core region."""
        vis = patch_rect.intersected(self.boundingRect())
        if vis.isEmpty():
            return True
        inset_x = vis.width() * 0.12
        inset_y = vis.height() * 0.12
        core = vis.adjusted(inset_x, inset_y, -inset_x, -inset_y)
        check = core if not core.isEmpty() else vis
        return self._find_cached_hd(target_zoom, check) is not None

    def find_covering_fovea_zoom(
        self, target_zoom: float, anchor_scene: QPointF
    ) -> float | None:
        """Return highest fovea-cached zoom covering ``anchor_scene`` for ``target_zoom``."""
        t_zoom = max(MIN_ZOOM, float(target_zoom))
        best_z: float | None = None
        for f_zoom, f_rect, f_pm, _f_bytes in reversed(self._fovea_cache.values()):
            if f_pm.isNull():
                continue
            if not (
                _HD_CACHE_ZOOM_MIN_RATIO * t_zoom <= f_zoom <= _HD_CACHE_ZOOM_MAX_RATIO * t_zoom
            ):
                continue
            if f_rect.contains(anchor_scene) and (best_z is None or f_zoom > best_z):
                best_z = f_zoom
        return best_z

    def clear_buffers(self) -> None:
        """Explicitly release all cached QPixmap/QImage buffers for bounded RAM."""
        self._hires_pixmap = None
        self._hires_scale = 0.0
        self._deferred_hires = None
        self._hd_pixmap = None
        self._hd_rect = QRectF()
        self._hd_zoom = 0.0
        self._stream_hd_pixmap = None
        self._stream_hd_rect = QRectF()
        self._stream_hd_zoom = 0.0
        self._stream_hd_gen = 0
        self._draft_hd_pixmap = None
        self._draft_hd_rect = QRectF()
        self._draft_hd_zoom = 0.0
        self._draft_hd_gen = 0
        self._inflight_hd_spec = None
        self._deferred_hd = None
        self._pending_allow_draft = None
        self._pending_burst_anchor = None
        self._hd_cache.clear()
        self._hd_cache_bytes = 0
        self._fovea_cache.clear()
        self._fovea_cache_bytes = 0
        self._tile_pixmaps.clear()
        self._base_pixmap = QPixmap()

    def has_matching_inflight(
        self,
        target_zoom: float,
        visible_rect: QRectF,
        *,
        anchor_scene: QPointF | None = None,
        allow_leapfrog: bool = False,
    ) -> bool:
        """Return True if an active PDFium job already covers ``(target_zoom, visible_rect)``."""
        if self._renderer is None or not self._renderer.has_interactive_vp_work():
            return False
        spec = self._inflight_hd_spec
        if spec is None:
            return False
        inf_z, inf_rect = spec
        clip = visible_rect.intersected(self.boundingRect())
        if clip.isEmpty():
            return False
        t_zoom = float(target_zoom)
        if (
            abs(t_zoom - inf_z) / max(inf_z, 0.01) <= 0.02
            and self._rect_contains_with_tol(inf_rect, clip, t_zoom)
        ):
            return True
        # During rapid zoom-in bursts, a leapfrog render up to 4.0x ahead (1.95x burst or
        # 2.25x*1.75x fovea advance) covering the cursor anchor satisfies intermediate notches.
        if (self._interactive_zooming or allow_leapfrog) and t_zoom <= inf_z <= t_zoom * 4.0:
            check_pt = anchor_scene if anchor_scene is not None else clip.center()
            return inf_rect.contains(check_pt)
        return False

    def _clear_inflight_spec_if_done(self, gen: int) -> None:
        if (
            gen >= self._generation
            or self._renderer is None
            or not self._renderer.has_interactive_vp_work()
        ):
            self._inflight_hd_spec = None

    def _promote_hd_pixmap(self, gen: int, zoom: float, rect: QRectF, pm: QPixmap) -> None:
        new_rect = QRectF(rect)
        self._hd_pixmap = pm
        self._hd_rect = new_rect
        self._hd_zoom = float(zoom)
        self._stream_hd_pixmap = None
        self._stream_hd_rect = QRectF()
        self._stream_hd_zoom = 0.0
        self._draft_hd_pixmap = None
        self._draft_hd_rect = QRectF()
        self._draft_hd_zoom = 0.0
        self._clear_inflight_spec_if_done(gen)
        self._store_hd_cache(zoom, new_rect, pm)
        self._applied_generation = max(self._applied_generation, gen)
        self._last_crisp_tier = select_tile_zoom_tier(zoom)
        self._last_hd_swap_time = time.perf_counter()
        self.update()

    def _promote_hd(self, gen: int, zoom: float, rect: QRectF, img: QImage) -> None:
        self._promote_hd_pixmap(gen, zoom, rect, QPixmap.fromImage(img))

    def apply_hd_draft(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: QRectF,
        img: QImage,
    ) -> None:
        """Immediately display fast Pass-1 aliased draft while Pass-2 AA renders."""
        if (
            doc_key != self._doc_key
            or source_page_index != self._source_page_index
            or gen <= self._applied_generation
            or (self._interactive_zooming and gen <= self._stream_hd_gen)
            or gen < self._draft_hd_gen
            or img.isNull()
        ):
            return
        self._draft_hd_pixmap = QPixmap.fromImage(img)
        self._draft_hd_rect = QRectF(rect)
        self._draft_hd_zoom = float(zoom)
        self._draft_hd_gen = gen
        self.update()

    def flush_deferred_hd(self) -> bool:
        """Promote any background-rendered L1/L2 image deferred during active smooth zoom."""
        promoted = False
        pending_hires = self._deferred_hires
        if pending_hires is not None:
            self._deferred_hires = None
            _hgen, hscale, himg = pending_hires
            self._promote_hires(hscale, himg)
            promoted = True
        pending = self._deferred_hd
        if pending is not None:
            self._deferred_hd = None
            gen, zoom, rect, img = pending
            if (
                self._stream_hd_pixmap is not None
                and not self._stream_hd_pixmap.isNull()
                and self._stream_hd_gen == gen
                and abs(self._stream_hd_zoom - zoom) < 1e-6
            ):
                self._promote_hd_pixmap(gen, zoom, rect, self._stream_hd_pixmap)
            else:
                self._promote_hd(gen, zoom, rect, img)
            promoted = True
        elif self._stream_hd_pixmap is not None:
            self._stream_hd_pixmap = None
            self._stream_hd_rect = QRectF()
            self._stream_hd_zoom = 0.0
        return promoted

    def apply_hd_viewport(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: QRectF,
        img: QImage,
        *,
        current_view_zoom: float | None = None,
    ) -> None:
        if (
            doc_key != self._doc_key
            or source_page_index != self._source_page_index
            or img.isNull()
        ):
            return
        new_rect = QRectF(rect)
        pm = QPixmap.fromImage(img)
        # Always populate the byte-budgeted HD cache so zoom-out hits 0 ms immediately
        self._store_hd_cache(zoom, new_rect, pm)
        if gen < self._applied_generation or (
            self._interactive_zooming and gen < self._stream_hd_gen
        ):
            self._clear_inflight_spec_if_done(gen)
            return
        # Never downgrade an already-sharper displayed HD layer with a late lower-zoom frame
        # well below current view zoom (still retained in _hd_cache for zoom-out & outer rings).
        z_f = float(zoom)
        if current_view_zoom is not None and current_view_zoom > 0.0:
            active_z = (
                self._stream_hd_zoom
                if (
                    self._interactive_zooming
                    and self._stream_hd_pixmap is not None
                    and not self._stream_hd_pixmap.isNull()
                )
                else (
                    self._hd_zoom
                    if (self._hd_pixmap is not None and not self._hd_pixmap.isNull())
                    else 0.0
                )
            )
            if (
                z_f < current_view_zoom * 0.90
                and active_z > z_f * 1.05
                and active_z >= current_view_zoom * 0.75
            ):
                self._clear_inflight_spec_if_done(gen)
                self.update()
                return
        # Stream completed 0.01 ms RGB32 renders immediately onto screen during active zoom
        # bursts while retaining _deferred_hd promotion on settle.
        if self._interactive_zooming and (
            (self._hd_pixmap is not None and not self._hd_pixmap.isNull())
            or not self._base_pixmap.isNull()
        ):
            self._stream_hd_pixmap = pm
            self._stream_hd_rect = new_rect
            self._stream_hd_zoom = z_f
            self._stream_hd_gen = max(self._stream_hd_gen, gen)
            if gen >= self._draft_hd_gen:
                self._draft_hd_pixmap = None
                self._draft_hd_rect = QRectF()
                self._draft_hd_zoom = 0.0
            self._clear_inflight_spec_if_done(gen)
            self._deferred_hd = (gen, z_f, new_rect, img)
            self._last_hd_swap_time = time.perf_counter()
            self.update()
            return
        self._deferred_hd = None
        self._promote_hd_pixmap(gen, z_f, new_rect, pm)

    def _compute_settled_overscan_rect(
        self, clip: QRectF, zoom: float, dpr: float
    ) -> QRectF:
        """Expand ``clip`` by ~11% per side within page bounds and bitmap-side cap."""
        bounds = self.boundingRect()
        eff_scale = max(0.05, float(zoom) * max(1.0, float(dpr)))
        max_side_pt = float(MAX_VIEWPORT_BITMAP_SIDE - 4) / eff_scale
        avail_x = max(0.0, (max_side_pt - clip.width()) * 0.5)
        avail_y = max(0.0, (max_side_pt - clip.height()) * 0.5)
        ow = min(clip.width() * _HD_SETTLED_OVERSCAN, avail_x)
        oh = min(clip.height() * _HD_SETTLED_OVERSCAN, avail_y)
        if ow <= 0.0 and oh <= 0.0:
            return clip
        return clip.adjusted(-ow, -oh, ow, oh).intersected(bounds)

    def _current_displayed_zoom_for(self, clip: QRectF, dpr: float) -> float:
        """Estimate the best currently displayed resolution covering ``clip`` (in zoom units)."""
        best = 0.0
        if (
            self._interactive_zooming
            and self._stream_hd_pixmap is not None
            and not self._stream_hd_pixmap.isNull()
            and self._stream_hd_rect.intersects(clip)
        ):
            best = max(best, self._stream_hd_zoom)
        if (
            self._hd_pixmap is not None
            and not self._hd_pixmap.isNull()
            and self._hd_rect.intersects(clip)
        ):
            best = max(best, self._hd_zoom)
        clip_area = max(1e-6, clip.width() * clip.height())
        for cache in (self._hd_cache, self._fovea_cache):
            for c_zoom, c_rect, c_pm, _c_bytes in reversed(cache.values()):
                if c_pm.isNull():
                    continue
                inter = c_rect.intersected(clip)
                if not inter.isEmpty() and (inter.width() * inter.height()) >= 0.40 * clip_area:
                    best = max(best, c_zoom)
        if best > 0.0:
            return best
        base_scale = (
            self._hires_scale
            if (self._hires_pixmap is not None and not self._hires_pixmap.isNull())
            else self._base_scale
        )
        return (base_scale / max(1.0, float(dpr))) if base_scale > 0.0 else 0.0

    def should_allow_smooth_draft(
        self, target_zoom: float, visible_rect: QRectF, dpr: float = 1.0
    ) -> bool:
        """Return True only when displayed resolution is <0.45x target AND page EMA >= 45 ms."""
        if self._renderer is None:
            return False
        clip = visible_rect.intersected(self.boundingRect())
        if clip.isEmpty():
            return False
        clamped_zoom = max(MIN_ZOOM, min(MAX_ZOOM, float(target_zoom)))
        cur_ref_z = self._current_displayed_zoom_for(clip, max(1.0, float(dpr)))
        cur_res_ratio = (cur_ref_z / clamped_zoom) if cur_ref_z > 0.0 else 0.0
        page_ema = self._renderer.page_render_ms(self._doc_key, self._source_page_index)
        return cur_res_ratio < _DRAFT_SUPPRESS_RES_RATIO and page_ema >= _DRAFT_SUPPRESS_EMA_MS

    def _should_use_draft(
        self,
        clamped_zoom: float,
        clip: QRectF,
        eff_dpr: float,
        allow_draft: bool | None,
    ) -> bool:
        if self._renderer is None or allow_draft is False:
            return False
        cur_ref_z = self._current_displayed_zoom_for(clip, eff_dpr)
        cur_res_ratio = (cur_ref_z / clamped_zoom) if cur_ref_z > 0.0 else 0.0
        page_ema = self._renderer.page_render_ms(self._doc_key, self._source_page_index)
        if allow_draft is True:
            return True
        if self._interactive_zooming:
            return (
                cur_res_ratio < _DRAFT_SUPPRESS_RES_RATIO
                and page_ema >= _DRAFT_SUPPRESS_EMA_MS
            )
        jump_ratio = (
            max(clamped_zoom / cur_ref_z, cur_ref_z / clamped_zoom)
            if cur_ref_z > 0.0
            else _HD_PROACTIVE_DRAFT_JUMP_RATIO
        )
        return jump_ratio >= _HD_PROACTIVE_DRAFT_JUMP_RATIO or self._renderer.is_slow_page(
            self._doc_key, self._source_page_index
        )

    def request_hd_viewport(
        self,
        target_zoom: float,
        visible_rect: QRectF,
        *,
        dpr: float = 1.0,
        allow_draft: bool | None = None,
        anchor_scene: QPointF | None = None,
    ) -> None:
        """Request a clipped 1-shot HD viewport render (0% overscan draft, 11% settled AA)."""
        eff_allow_draft = allow_draft if allow_draft is not None else self._pending_allow_draft
        eff_anchor = anchor_scene if anchor_scene is not None else self._pending_burst_anchor
        self._pending_allow_draft = None
        self._pending_burst_anchor = None
        if self._renderer is None:
            return
        if self._pdf_bytes is None and self._doc_path is None:
            return
        # Skip L2 viewport render completely when L1 full-page Hi-Res covers this zoom (0 ms!)
        if self.hires_covers_zoom(target_zoom, dpr):
            self._renderer.cancel_pending_viewport()
            return
        # Serve exact-zoom AND covering higher-res cached bitmaps with 0 ms reload!
        cached = self._find_cached_hd(target_zoom, visible_rect)
        if cached is not None:
            c_zoom, c_rect, c_pm = cached
            self._renderer.cancel_pending_viewport()
            self._generation += 1
            self._applied_generation = max(self._applied_generation, self._generation)
            self._hd_pixmap = c_pm
            self._hd_rect = QRectF(c_rect)
            self._hd_zoom = float(c_zoom)
            self._stream_hd_pixmap = None
            self._stream_hd_rect = QRectF()
            self._stream_hd_zoom = 0.0
            self._draft_hd_pixmap = None
            self._draft_hd_rect = QRectF()
            self._draft_hd_zoom = 0.0
            self._inflight_hd_spec = None
            self._deferred_hd = None
            self.update()
            return
        bounds = self.boundingRect()
        clip = visible_rect.intersected(bounds)
        if clip.isEmpty():
            return
        clamped_zoom = max(MIN_ZOOM, min(MAX_ZOOM, float(target_zoom)))
        eff_dpr = max(1.0, float(dpr))
        if self.has_matching_inflight(clamped_zoom, clip, anchor_scene=eff_anchor):
            return
        self._generation += 1
        use_draft = self._should_use_draft(clamped_zoom, clip, eff_dpr, eff_allow_draft)
        settled_aa_clip = self._compute_settled_overscan_rect(clip, clamped_zoom, eff_dpr)
        if use_draft:
            # Pass 1 draft: 0% overscan; auto-chained Pass 2 uses 11% overscan only when settled
            req_clip = clip
            aa_clip: QRectF | None = None if self._interactive_zooming else settled_aa_clip
        elif self._interactive_zooming:
            # Mid-burst single-pass: 0% overscan for lowest latency
            req_clip = clip
            aa_clip = None
        else:
            # Settled high-zoom AA: 11% overscan so revisiting levels hits cache reliably
            req_clip = settled_aa_clip
            aa_clip = None
        self._inflight_hd_spec = (clamped_zoom, QRectF(req_clip))
        req = ViewportRenderRequest(
            generation=self._generation,
            doc_key=self._doc_key,
            pdf_bytes=self._pdf_bytes,
            doc_path=self._doc_path,
            source_page_index=self._source_page_index,
            rotation_delta=self._page_rotation_delta,
            page_width_pt=float(bounds.width()),
            page_height_pt=float(bounds.height()),
            zoom=clamped_zoom,
            dpr=eff_dpr,
            clip_scene_rect=req_clip,
            draft=use_draft,
            aa_clip_scene_rect=aa_clip,
            priority=RenderPriority.INTERACTIVE_VP,
            speculative=False,
            cache_bucket="vp",
        )
        self._renderer.submit(req)

    def _on_async_tile_ready(
        self, gen: int, zoom_milli: int, col: int, row: int, img: object
    ) -> None:
        self._pending_keys.discard((zoom_milli, col, row))
        if gen != self._generation or not isinstance(img, QImage) or img.isNull():
            return
        self._cache.put_tile(self._doc_key, self._page_index, zoom_milli, col, row, img)
        self._get_or_cache_pixmap(zoom_milli, col, row, img)
        actual_zoom = zoom_milli / 1000.0
        tile_pt = self._cache.tile_size / actual_zoom
        tile_rect = QRectF(
            col * tile_pt,
            row * tile_pt,
            img.width() / actual_zoom,
            img.height() / actual_zoom,
        )
        self.update(tile_rect.adjusted(-1.0, -1.0, 1.0, 1.0))

    def _draw_cached_tier(
        self,
        painter: QPainter,
        exposed: QRectF,
        tier: float,
    ) -> None:
        zoom_milli = max(1, round(tier * 1000.0))
        actual_zoom = zoom_milli / 1000.0
        tile_pt = self._cache.tile_size / actual_zoom
        col_start, col_end, row_start, row_end = self._cache.visible_tile_indices(
            self._page_rect,
            exposed.left(),
            exposed.top(),
            exposed.right(),
            exposed.bottom(),
            actual_zoom,
        )
        for row in range(row_start, row_end + 1):
            for col in range(col_start, col_end + 1):
                pm = self._tile_pixmaps.get((zoom_milli, col, row))
                if pm is None:
                    cached_img = self._cache.get_cached_tile(
                        self._doc_key, self._page_index, actual_zoom, col, row
                    )
                    if cached_img is None or cached_img.isNull():
                        continue
                    pm = self._get_or_cache_pixmap(zoom_milli, col, row, cached_img)
                target = QRectF(
                    col * tile_pt,
                    row * tile_pt,
                    pm.width() / actual_zoom,
                    pm.height() / actual_zoom,
                )
                painter.drawPixmap(target, pm, QRectF(pm.rect()))

    def _dispatch_workers(
        self,
        zoom_milli: int,
        missing_coords: list[tuple[int, int]],
        center_pt: QPointF,
    ) -> None:
        actual_zoom = zoom_milli / 1000.0
        tile_pt = self._cache.tile_size / actual_zoom
        cx, cy = float(center_pt.x()), float(center_pt.y())
        ordered = sorted(
            missing_coords,
            key=lambda rc: ((rc[0] + 0.5) * tile_pt - cx) ** 2
            + ((rc[1] + 0.5) * tile_pt - cy) ** 2,
        )
        pool = QThreadPool.globalInstance()
        for col, row in ordered:
            key = (zoom_milli, col, row)
            if key in self._pending_keys:
                continue
            self._pending_keys.add(key)
            worker = _AsyncTileWorker(
                self._doc_path,
                self._pdf_bytes,
                self._source_page_index,
                self._page_rotation,
                zoom_milli,
                col,
                row,
                self._cache.tile_size,
                self._generation,
                self._tile_signals,
            )
            pool.start(worker)

    def prefetch_tiles_for_zoom(self, target_zoom: float, visible_rect: QRectF) -> None:
        """Start rendering HD content for ``target_zoom`` immediately during zoom animation."""
        if self._renderer is not None:
            self.request_hd_viewport(target_zoom, visible_rect)
            return
        if self._doc_path is None and self._pdf_bytes is None:
            return
        tier = select_tile_zoom_tier(target_zoom)
        if self._prefetch_tier is not None and abs(tier - self._prefetch_tier) > 1e-6:
            self._generation += 1
            self._pending_keys.clear()
        self._prefetch_tier = tier

        bounds = self.boundingRect()
        exposed = visible_rect.intersected(bounds)
        if exposed.isEmpty():
            return
        zoom_milli = max(1, round(tier * 1000.0))
        actual_zoom = zoom_milli / 1000.0
        col_start, col_end, row_start, row_end = self._cache.visible_tile_indices(
            self._page_rect,
            exposed.left(),
            exposed.top(),
            exposed.right(),
            exposed.bottom(),
            actual_zoom,
        )
        missing: list[tuple[int, int]] = []
        for row in range(row_start, row_end + 1):
            for col in range(col_start, col_end + 1):
                if (zoom_milli, col, row) in self._tile_pixmaps:
                    continue
                if (
                    self._cache.get_cached_tile(
                        self._doc_key, self._page_index, actual_zoom, col, row
                    )
                    is not None
                ):
                    continue
                missing.append((col, row))
        if missing:
            self._dispatch_workers(zoom_milli, missing, exposed.center())

    def set_interactive_zooming(self, active: bool) -> None:
        """Toggle lag-free interactive mode (never invokes PyMuPDF rasterization while True)."""
        self._interactive_zooming = bool(active)

    def _get_or_cache_pixmap(
        self,
        zoom_milli: int,
        col: int,
        row: int,
        tile_img: object,
    ) -> QPixmap:
        key = (zoom_milli, col, row)
        pm = self._tile_pixmaps.get(key)
        if pm is not None:
            self._tile_pixmaps.move_to_end(key)
            return pm
        pm = QPixmap.fromImage(tile_img)  # type: ignore[arg-type]
        self._tile_pixmaps[key] = pm
        while len(self._tile_pixmaps) > _MAX_TILE_PIXMAPS:
            self._tile_pixmaps.popitem(last=False)
        return pm

    @property
    def page_rect(self) -> pymupdf.Rect:
        """PDF page bounds in point coordinates."""
        return self._page_rect

    def boundingRect(self) -> QRectF:  # noqa: N802
        """Return page bounding rectangle in PDF point coordinates."""
        return QRectF(0.0, 0.0, float(self._page_rect.width), float(self._page_rect.height))

    @staticmethod
    def _draw_cropped_pixmap(
        painter: QPainter,
        dest_rect: QRectF,
        pixmap: QPixmap,
        exposed: QRectF,
    ) -> None:
        """Blit only the visible slice of ``pixmap`` inside ``exposed`` (zero wasted transform)."""
        vis = exposed.intersected(dest_rect)
        if vis.isEmpty() or dest_rect.width() <= 0.0 or dest_rect.height() <= 0.0:
            return
        pw = float(pixmap.width())
        ph = float(pixmap.height())
        sx = (vis.left() - dest_rect.left()) / dest_rect.width() * pw
        sy = (vis.top() - dest_rect.top()) / dest_rect.height() * ph
        sw = vis.width() / dest_rect.width() * pw
        sh = vis.height() / dest_rect.height() * ph
        painter.drawPixmap(vis, pixmap, QRectF(sx, sy, sw, sh))

    def _paint_l2_stack(
        self,
        painter: QPainter,
        bounds: QRectF,
        exposed: QRectF,
        raw_zoom: float,
        dpr: float,
        use_l1: bool,
    ) -> None:
        """Draw zero-overdraw exact L2 or retained concentric multi-layer crisp stack."""
        # Collect unique full-AA layers intersecting exposed (streamed, active HD, and cache)
        seen_ids: set[int] = set()
        aa_layers: list[tuple[float, QRectF, QPixmap]] = []
        fovea_layers: list[tuple[float, QRectF, QPixmap]] = []

        def _add_aa(z: float, r: QRectF, pm: QPixmap | None) -> None:
            if pm is None or pm.isNull() or z <= 0.0 or not r.intersects(exposed):
                return
            pid = id(pm)
            if pid in seen_ids:
                return
            seen_ids.add(pid)
            aa_layers.append((z, r, pm))

        if self._interactive_zooming:
            _add_aa(self._stream_hd_zoom, self._stream_hd_rect, self._stream_hd_pixmap)
        _add_aa(self._hd_zoom, self._hd_rect, self._hd_pixmap)
        for c_zoom, c_rect, c_pm, _c_bytes in reversed(self._hd_cache.values()):
            _add_aa(c_zoom, c_rect, c_pm)

        # Include pre-baked fovea patches ONLY inside the moire-safe composite band
        # [0.50x .. 2.35x] so idle 1.0x view never displays 2.5x/5.5x downscale seams.
        min_fovea_z = _FOVEA_PAINT_MIN_RATIO * raw_zoom
        max_fovea_z = _FOVEA_PAINT_MAX_RATIO * raw_zoom
        for f_zoom, f_rect, f_pm, _f_bytes in reversed(self._fovea_cache.values()):
            if f_pm.isNull() or not (min_fovea_z <= f_zoom <= max_fovea_z):
                continue
            if not f_rect.intersects(exposed):
                continue
            pid = id(f_pm)
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
            fovea_layers.append((f_zoom, f_rect, f_pm))

        # Fast-path: single zero-overdraw blit when one full-AA layer covers exposed sharply
        best_single: tuple[QRectF, QPixmap] | None = None
        best_single_score: tuple[int, float] = (9, float("inf"))
        for lz, lr, lpm in (*aa_layers, *fovea_layers):
            if (
                0.90 * raw_zoom <= lz <= _HD_CACHE_ZOOM_MAX_RATIO * raw_zoom
                and self._rect_contains_with_tol(lr, exposed, raw_zoom)
            ):
                ratio = lz / max(raw_zoom, 1e-4)
                tier = 0 if ratio >= 0.98 else 1
                score = (tier, abs(math.log(max(ratio, 1e-3))))
                if score < best_single_score:
                    best_single_score = score
                    best_single = (lr, lpm)
        if best_single is not None:
            self._draw_cropped_pixmap(painter, best_single[0], best_single[1], exposed)
            return

        # Retained multi-layer crisp stack: keep sharp prior zoom layers underneath
        # during multi-level zoom-out instead of snapping to blurry L0/L1.
        base_scale = self._hires_scale if use_l1 else self._base_scale
        base_eff_zoom = (base_scale / max(1.0, dpr)) if base_scale > 0.0 else 0.0
        # Tuple: (sweet_spot_1to1, effective_zoom, priority_aa, rect, pixmap)
        # Near-1:1 native AA layers [0.95x..1.45x] outrank >1.45x downscaled layers so hairline
        # CAD vectors stay razor sharp when a pre-baked fovea already matches the target zoom,
        # while zoom-out stacks (>1.45x) preserve strict sharpest-on-top ordering.
        sweet_lo = 0.95 * raw_zoom
        sweet_hi = 1.45 * raw_zoom
        candidates: list[tuple[int, float, int, QRectF, QPixmap]] = []
        for lz, lr, lpm in aa_layers:
            if lz <= base_eff_zoom * 1.05 or lz > raw_zoom * 8.0:
                continue
            vis = lr.intersected(exposed)
            if vis.width() * raw_zoom < 12.0 or vis.height() * raw_zoom < 12.0:
                continue
            sweet = 1 if sweet_lo <= lz <= sweet_hi else 0
            candidates.append((sweet, lz, 1, lr, lpm))

        for fz, fr, fpm in fovea_layers:
            if fz <= base_eff_zoom * 1.05:
                continue
            vis = fr.intersected(exposed)
            if vis.width() * raw_zoom < 12.0 or vis.height() * raw_zoom < 12.0:
                continue
            sweet = 1 if sweet_lo <= fz <= sweet_hi else 0
            candidates.append((sweet, fz, 1, fr, fpm))

        if (
            self._draft_hd_pixmap is not None
            and not self._draft_hd_pixmap.isNull()
            and self._draft_hd_rect.intersects(exposed)
        ):
            # Keep aliased draft strictly below >=0.45x AA layers so draft never pops over AA
            draft_eff = max(0.05, self._draft_hd_zoom * 0.44)
            if draft_eff > base_eff_zoom * 1.02:
                candidates.append((0, draft_eff, 0, self._draft_hd_rect, self._draft_hd_pixmap))

        # Sort from sharpest to coarsest so we can cull occluded lower layers and skip L0/L1
        candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        selected_top_down: list[tuple[QRectF, QPixmap]] = []
        selected_vis_rects: list[QRectF] = []
        fully_covered = False

        for _sweet, _ez, _prio, lr, lpm in candidates:
            vis = lr.intersected(exposed)
            if any(
                self._rect_contains_with_tol(higher_r, vis, raw_zoom)
                for higher_r in selected_vis_rects
            ):
                continue
            covers_all = self._rect_contains_with_tol(lr, exposed, raw_zoom)
            if len(selected_top_down) < _MAX_PAINT_STACK_LAYERS:
                selected_top_down.append((lr, lpm))
                selected_vis_rects.append(vis)
                if covers_all:
                    fully_covered = True
                    break
            elif covers_all:
                # Replace the coarsest non-covering slot with this full-viewport crisp floor
                selected_top_down[-1] = (lr, lpm)
                selected_vis_rects[-1] = vis
                fully_covered = True
                break

        if not fully_covered:
            if use_l1:
                self._draw_cropped_pixmap(painter, bounds, self._hires_pixmap, exposed)  # type: ignore[arg-type]
            elif not self._base_pixmap.isNull():
                self._draw_cropped_pixmap(painter, bounds, self._base_pixmap, exposed)

        # Paint bottom-to-top (widest/coarser crisp layer first, sharpest center last)
        for lr, lpm in reversed(selected_top_down):
            self._draw_cropped_pixmap(painter, lr, lpm, exposed)

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        """Render cropped L0/L1 overview or retained multi-layer L2 PDFium stack."""
        _ = widget
        bounds = self.boundingRect()
        painter.fillRect(bounds, QColor(255, 255, 255))

        exposed = option.exposedRect.intersected(bounds)
        if exposed.isEmpty():
            return

        transform = painter.worldTransform()
        raw_zoom = math.hypot(transform.m11(), transform.m12())
        if raw_zoom <= 1e-6:
            raw_zoom = 1.0
        dev = painter.device()
        try:
            dpr = max(1.0, float(dev.devicePixelRatioF())) if dev is not None else 1.0
        except Exception:
            dpr = 1.0
        eff_zoom = raw_zoom * dpr

        hires_valid = self._hires_pixmap is not None and not self._hires_pixmap.isNull()
        need_l2 = (not hires_valid) or (eff_zoom > self._hires_scale * 1.05)
        use_l1 = hires_valid and (eff_zoom > self._base_scale * 1.05 or self._base_pixmap.isNull())

        if not need_l2:
            if use_l1:
                self._draw_cropped_pixmap(painter, bounds, self._hires_pixmap, exposed)  # type: ignore[arg-type]
            elif not self._base_pixmap.isNull():
                self._draw_cropped_pixmap(painter, bounds, self._base_pixmap, exposed)
        else:
            self._paint_l2_stack(painter, bounds, exposed, raw_zoom, dpr, use_l1)

        # Never dispatch partial-exposedRect HD renders from inside paint()!
        if self._renderer is None:
            if self._interactive_zooming:
                if self._last_crisp_tier is not None:
                    self._draw_cached_tier(painter, exposed, self._last_crisp_tier)
            else:
                tier = select_tile_zoom_tier(raw_zoom)
                self._draw_cached_tier(painter, exposed, tier)
                self._last_crisp_tier = tier

        border_pen = QPen(QColor(150, 160, 175))
        border_pen.setCosmetic(True)
        border_pen.setWidthF(1.0)
        painter.setPen(border_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(bounds)


class PdfCanvasView(QGraphicsView):
    """Tiled PDF canvas supporting smooth anchored zoom, selection handles, and drafting."""

    zoom_changed = Signal(float)
    calibration_segment_picked = Signal(object, object)
    measurement_created = Signal(object)
    stamp_place_requested = Signal(object)
    stamp_changed = Signal(int, object)
    measurement_changed = Signal(int, object)
    measurement_preview = Signal(int, object)
    annotation_created = Signal(object)
    annotation_changed = Signal(int, object)
    redaction_created = Signal(object)
    redaction_changed = Signal(int, object)
    element_edit_requested = Signal(str, int)
    element_selected = Signal(str, int)
    selection_changed_keys = Signal(object)
    selection_cleared = Signal()
    context_menu_requested = Signal(object, object)
    delete_selected_requested = Signal()
    copy_requested = Signal()
    copy_style_requested = Signal()
    duplicate_requested = Signal()
    paste_requested = Signal()
    paste_style_requested = Signal()
    group_requested = Signal()
    ungroup_requested = Signal()
    lock_toggle_requested = Signal()
    mode_shortcut_requested = Signal(object)
    paint_layer_changed = Signal(object)
    paint_strokes_changed = Signal(object, object)
    pdf_file_dropped = Signal(Path)
    cursor_coords_changed = Signal(float, float)
    native_object_selected = Signal(object)
    native_object_changed = Signal(object)
    native_object_copy_requested = Signal(object)
    native_object_convert_requested = Signal(object)
    native_object_context_menu_requested = Signal(object, object)
    native_area_selected = Signal(object, object)
    native_area_cancelled = Signal()
    inline_text_changed = Signal(int, str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setBackgroundBrush(QColor(225, 229, 235))
        self.setScene(self._scene)

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        # Native Qt raster viewport avoids QOpenGLWidget FBO swap flicker/tearing on Windows 11
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontSavePainterState, True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self._scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

        self._page_item: TiledPageItem | None = None
        self._current_page_number: int = 1
        self._mode: ViewerMode = ViewerMode.SELECT
        self._calibration: ScaleCalibration = ScaleCalibration.from_ratio(1.0)
        self._unit: MeasureUnit = MeasureUnit.M
        self._zoom_factor: float = 1.0

        self._measurement_items: dict[int, SelectableMeasurementItem] = {}
        self._stamp_items: dict[int, TransformableStampItem] = {}
        self._annotation_items: dict[int, TransformableAnnotationItem] = {}
        self._redaction_items: dict[int, TransformableRedactionItem] = {}
        self._flattened_items: list[QGraphicsItem] = []
        self._native_items: dict[str, NativeObjectOverlayItem] = {}
        self._native_objects_visible = False
        self._native_area_dragging: bool = False
        self._native_area_origin: Point2D | None = None
        self._native_area_preview_item: QGraphicsRectItem | None = None
        self._native_region_item: QGraphicsRectItem | None = None
        self._syncing_selection = False
        self._pdf_renderer = AsyncPdfViewportRenderer(self)
        self._pdf_renderer.viewport_ready.connect(self._on_hd_viewport_ready)
        self._pdf_renderer.viewport_draft_ready.connect(self._on_hd_draft_ready)
        self._pdf_renderer.speculative_ready.connect(self._on_speculative_ready)
        self._pdf_renderer.full_page_ready.connect(self._on_full_page_hires_ready)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown_renderer)
        self._smooth_target_zoom: float | None = None
        self._smooth_anchor_vp: QPointF | None = None
        self._smooth_anchor_scene: QPointF | None = None
        self._last_zoom_anchor_scene: QPointF | None = None
        self._subpixel_tx: float = 0.0
        self._subpixel_ty: float = 0.0
        self._updating_transform: bool = False
        self._smooth_last_tick: float = 0.0
        self._smooth_last_hd_zoom: float = 0.0
        self._wheel_in_times: deque[float] = deque(maxlen=12)
        self._last_cursor_vp_pos: QPointF | None = None
        self._last_hover_baked_vp_pos: QPointF | None = None
        self._last_hover_baked_zoom: float = 0.0
        self._smooth_zoom_timer = QTimer(self)
        self._smooth_zoom_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._smooth_zoom_timer.setInterval(16)
        self._smooth_zoom_timer.timeout.connect(self._on_smooth_zoom_tick)
        self._hd_refine_timer = QTimer(self)
        self._hd_refine_timer.setSingleShot(True)
        self._hd_refine_timer.setInterval(65)
        self._hd_refine_timer.timeout.connect(self._finish_interactive_zoom)
        self._hd_request_timer = QTimer(self)
        self._hd_request_timer.setSingleShot(True)
        self._hd_request_timer.setInterval(0)
        self._hd_request_timer.timeout.connect(self._dispatch_coalesced_hd)
        self._pending_hd_target: tuple[float, QRectF] | None = None
        self._pending_hd_burst_target: tuple[float, QPointF | None] | None = None
        self._pan_hd_timer = QTimer(self)
        self._pan_hd_timer.setSingleShot(True)
        self._pan_hd_timer.setInterval(12)
        self._pan_hd_timer.timeout.connect(self._on_pan_hd_timeout)
        self._hires_idle_timer = QTimer(self)
        self._hires_idle_timer.setSingleShot(True)
        self._hires_idle_timer.setInterval(300)
        self._hires_idle_timer.timeout.connect(self._start_idle_hires)
        self._hover_fovea_timer = QTimer(self)
        self._hover_fovea_timer.setSingleShot(True)
        self._hover_fovea_timer.setInterval(130)
        self._hover_fovea_timer.timeout.connect(self._on_hover_fovea_timeout)
        self._settle_lookahead_timer = QTimer(self)
        self._settle_lookahead_timer.setSingleShot(True)
        self._settle_lookahead_timer.setInterval(180)
        self._settle_lookahead_timer.timeout.connect(self._on_settle_lookahead_timeout)
        self._burst_settle_timer = QTimer(self)
        self._burst_settle_timer.setSingleShot(True)
        self._burst_settle_timer.setInterval(55)
        self._burst_settle_timer.timeout.connect(self._on_burst_settle_timeout)
        self.horizontalScrollBar().valueChanged.connect(self._on_viewport_scrolled)
        self.verticalScrollBar().valueChanged.connect(self._on_viewport_scrolled)

        self._draft_points: list[Point2D] = []
        self._draft_preview_items: list[QGraphicsItem] = []
        self._guide_items: list[QGraphicsLineItem] = []
        self._hud_bg_item: QGraphicsRectItem | None = None
        self._hud_text_item: QGraphicsSimpleTextItem | None = None
        self._grid_mode: GridSnapMode = GridSnapMode.OBJECT
        self._middle_panning = False
        self._middle_pan_last_pos: QPointF | None = None
        self._highlight_drawing = False
        self._highlight_snap_ctrl = False
        self._highlight_color: tuple[float, float, float] = (1.0, 0.92, 0.2)
        self._highlight_width: float = 16.0
        self._highlight_opacity: float = 0.35
        self._polygon_sides: int = 5
        self._active_custom_shape: CustomShapeDefinition | None = None
        self._shape_dragging: bool = False
        self._pencil_drawing: bool = False
        # Resolution-independent vector MS Paint layer (8 authentic brushes + Eraser)
        self._paint_item: _PaintLayerItem | None = None
        self._paint_page_size: tuple[float, float] | None = None
        self._paint_strokes: list[PaintStroke] = []
        self._paint_next_uid: int = 1
        self._paint_active_samples: list[StrokeSample] = []
        self._paint_active_dots: list[SprayDot] = []
        self._paint_active_seed: int = 1
        self._paint_active_start_time: float = 0.0
        self._paint_pre_stroke_strokes: list[PaintStroke] | None = None
        self._paint_last_pt: Point2D | None = None
        self._painting_active: bool = False
        self._paint_eraser_dirty: bool = False
        self._spray_rng = random.Random()
        self._spray_timer = QTimer(self)
        self._spray_timer.setInterval(30)
        self._spray_timer.timeout.connect(self._on_spray_hold_tick)
        self._brush_cursor_item: QGraphicsEllipseItem | None = None
        self._group_drag_base: dict[tuple[str, int], QPointF] = {}
        self._inline_text_item: QGraphicsTextItem | None = None
        self._inline_text_uid: int | None = None
        self._paint_styles: dict[str, dict[str, object]] = {
            "pencil": {"color": (0.18, 0.18, 0.22), "width": 2.0, "opacity": 0.90},
            "pen": {"color": (0.08, 0.22, 0.72), "width": 3.0, "opacity": 1.0},
            "fineliner": {"color": (0.06, 0.06, 0.08), "width": 1.0, "opacity": 1.0},
            "brush": {"color": (0.85, 0.15, 0.15), "width": 10.0, "opacity": 0.88},
            "crayon": {"color": (0.45, 0.20, 0.72), "width": 10.0, "opacity": 0.90},
            "watercolor": {"color": (0.12, 0.50, 0.82), "width": 14.0, "opacity": 0.75},
            "marker": {"color": (1.0, 0.88, 0.15), "width": 16.0, "opacity": 0.50},
            "spray": {"color": (0.85, 0.15, 0.55), "width": 18.0, "opacity": 0.78},
            "eraser": {"color": (1.0, 1.0, 1.0), "width": 12.0, "opacity": 1.0},
        }
        self._tool_styles: dict[str, dict[str, object]] = {
            "line": {
                "color": [0.85, 0.12, 0.12],
                "line_width": 1.8,
                "line_style": "solid",
                "opacity": 1.0,
            },
            "shape": {
                "color": [0.12, 0.35, 0.85],
                "fill_color": [0.25, 0.55, 0.95],
                "bg_opacity": 0.12,
                "line_width": 1.8,
                "line_style": "solid",
                "opacity": 1.0,
            },
            "pencil": {"color": [0.85, 0.12, 0.12], "line_width": 2.5, "opacity": 1.0},
            "text": {
                "color": [0.1, 0.1, 0.12],
                "fill_color": [1.0, 1.0, 0.92],
                "bg_opacity": 0.85,
                "font_size": 12.0,
                "opacity": 1.0,
            },
            "markup": {"color": [0.9, 0.12, 0.12], "line_width": 1.8, "opacity": 0.95},
        }

        self._interaction_callbacks = InteractionCallbacks(
            get_grid_mode=lambda: self._grid_mode,
            get_other_rects=self.get_other_overlay_rects,
            show_guides=self.show_snap_guides,
            clear_guides=self.clear_snap_guides,
            show_hud=self.show_hud,
            hide_hud=self.hide_hud,
            preview_group_delta=self._preview_group_delta,
            clear_group_delta=self._clear_group_delta,
        )

        self._scene.selectionChanged.connect(self._on_scene_selection_changed)

    # ------------------------------------------------------------------
    # Properties & page management
    # ------------------------------------------------------------------

    @property
    def mode(self) -> ViewerMode:
        """Current interaction mode."""
        return self._mode

    @property
    def zoom_factor(self) -> float:
        """Current view zoom factor (1.0 == 100%)."""
        return self._zoom_factor

    @property
    def page_item(self) -> TiledPageItem | None:
        """Currently loaded tiled page item, if any."""
        return self._page_item

    @property
    def grid_mode(self) -> GridSnapMode:
        """Active Ctrl grid snapping frame (object-rotated or global page)."""
        return self._grid_mode

    def set_grid_mode(self, mode: GridSnapMode) -> None:
        """Switch Ctrl grid snapping between object-relative and global page grid."""
        self._grid_mode = mode

    def set_theme(self, dark: bool) -> None:
        """Update canvas background brush for light or dark theme."""
        self._scene.setBackgroundBrush(QColor("#262A33") if dark else QColor("#DCE1E8"))

    def show_snap_guides(
        self,
        segments: Sequence[tuple[QPointF, QPointF]],
        color: QColor,
    ) -> None:
        """Display temporary dashed snap guide lines over the page."""
        self.clear_snap_guides()
        pen = QPen(color, 1.1, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        for p0, p1 in segments:
            line = QGraphicsLineItem(p0.x(), p0.y(), p1.x(), p1.y())
            line.setPen(pen)
            line.setZValue(900.0)
            self._scene.addItem(line)
            self._guide_items.append(line)

    def clear_snap_guides(self) -> None:
        """Remove any temporary snap guide lines from the scene."""
        for item in self._guide_items:
            self._scene.removeItem(item)
        self._guide_items.clear()

    def show_hud(self, scene_pos: QPointF, text: str) -> None:
        """Show a compact screen-space HUD readout badge near ``scene_pos``."""
        if self._hud_bg_item is None or self._hud_text_item is None:
            self._hud_bg_item = QGraphicsRectItem()
            self._hud_bg_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            self._hud_bg_item.setPen(QPen(QColor(25, 118, 210, 210), 1.0))
            self._hud_bg_item.setBrush(QBrush(QColor(20, 24, 32, 230)))
            self._hud_bg_item.setZValue(1000.0)
            self._hud_text_item = QGraphicsSimpleTextItem(self._hud_bg_item)
            font = QFont()
            font.setPointSize(9)
            font.setBold(True)
            self._hud_text_item.setFont(font)
            self._hud_text_item.setBrush(QBrush(QColor(245, 248, 255)))
            self._scene.addItem(self._hud_bg_item)

        self._hud_text_item.setText(text)
        t_rect = self._hud_text_item.boundingRect()
        pad_x, pad_y = 6.0, 3.0
        self._hud_text_item.setPos(14.0 + pad_x, -t_rect.height() - 10.0 + pad_y)
        self._hud_bg_item.setRect(
            14.0,
            -t_rect.height() - 10.0,
            t_rect.width() + pad_x * 2.0,
            t_rect.height() + pad_y * 2.0,
        )
        self._hud_bg_item.setPos(scene_pos)
        self._hud_bg_item.setVisible(True)

    def hide_hud(self) -> None:
        """Hide the live HUD readout badge."""
        if self._hud_bg_item is not None:
            self._hud_bg_item.setVisible(False)

    def get_other_overlay_rects(
        self,
        exclude_kind: str,
        exclude_uid: int,
        exclude_group_id: int | None,
    ) -> list[QRectF]:
        """Return content scene rects of other overlays for magnetic edge snapping."""
        rects: list[QRectF] = []
        stores = (
            ("measurement", self._measurement_items),
            ("stamp", self._stamp_items),
            ("annotation", self._annotation_items),
            ("redaction", self._redaction_items),
        )
        for kind, store in stores:
            for uid, item in store.items():
                if kind == exclude_kind and uid == exclude_uid:
                    continue
                if exclude_group_id is not None and item.group_id == exclude_group_id:
                    continue
                rects.append(item.scene_content_rect())
        return rects

    def _apply_mode_cursor(self) -> None:
        if self._mode is ViewerMode.PAN:
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._mode is ViewerMode.SELECT:
            self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def _preview_group_delta(
        self, group_id: int, exclude_kind: str, exclude_uid: int, dx: float, dy: float
    ) -> None:
        """Visually move every sibling item in ``group_id`` together during live drag."""
        stores = (
            ("measurement", self._measurement_items),
            ("stamp", self._stamp_items),
            ("annotation", self._annotation_items),
            ("redaction", self._redaction_items),
        )
        for kind, store in stores:
            for uid, item in store.items():
                if kind == exclude_kind and uid == exclude_uid:
                    continue
                if item.group_id != group_id:
                    continue
                key = (kind, uid)
                if key not in self._group_drag_base:
                    self._group_drag_base[key] = QPointF(item.pos())
                base = self._group_drag_base[key]
                item.setPos(base.x() + dx, base.y() + dy)

    def _clear_group_delta(self, group_id: int) -> None:
        """Restore sibling preview offsets cleanly after group drag ends or cancels."""
        _ = group_id
        stores = {
            "measurement": self._measurement_items,
            "stamp": self._stamp_items,
            "annotation": self._annotation_items,
            "redaction": self._redaction_items,
        }
        for (kind, uid), base_pos in list(self._group_drag_base.items()):
            item = stores.get(kind, {}).get(uid)
            if item is not None:
                item.setPos(base_pos)
        self._group_drag_base.clear()

    def start_inline_text_edit(self, uid: int) -> bool:
        """Open an inline cursor-selectable text editor directly on the PDF preview."""
        self.finish_inline_text_edit()
        item = self._annotation_items.get(uid)
        if item is None:
            return False
        s = item.spec
        if s.kind not in (AnnotationKind.TEXT, AnnotationKind.TYPEWRITER, AnnotationKind.CALLOUT):
            return False
        ed = QGraphicsTextItem()
        ed.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        ed.setPos(QPointF(s.x + 2.0, s.y + 1.0))
        ed.setTextWidth(max(24.0, s.width - 4.0))
        font = QFont(s.font_family or "Arial")
        font.setPointSizeF(max(6.0, s.font_size))
        font.setBold(s.bold)
        font.setItalic(s.italic)
        font.setUnderline(s.underline)
        ed.setFont(font)
        rc, gc, bc = s.color
        ed.setDefaultTextColor(QColor.fromRgbF(rc, gc, bc))
        if s.rich_html:
            ed.setHtml(s.rich_html)
        else:
            ed.setPlainText(s.text or "")
        ed.setZValue(90.0)
        self._scene.addItem(ed)
        ed.setFocus(Qt.FocusReason.OtherFocusReason)
        self._inline_text_item = ed
        self._inline_text_uid = uid
        return True

    def apply_inline_char_format(self, fmt: QTextCharFormat) -> tuple[int, str, str] | None:
        """Apply ``fmt`` only to the selected substring inside the inline preview editor."""
        if self._inline_text_item is None or self._inline_text_uid is None:
            return None
        cursor = self._inline_text_item.textCursor()
        if not cursor.hasSelection():
            return None
        cursor.mergeCharFormat(fmt)
        self._inline_text_item.setTextCursor(cursor)
        plain = self._inline_text_item.toPlainText()
        html = self._inline_text_item.toHtml()
        uid = self._inline_text_uid
        self.inline_text_changed.emit(uid, plain, html)
        return (uid, plain, html)

    def finish_inline_text_edit(self) -> None:
        """Commit & close any active inline text editor on the PDF preview."""
        if self._inline_text_item is None:
            return
        uid = self._inline_text_uid
        plain = self._inline_text_item.toPlainText()
        html = self._inline_text_item.toHtml()
        self._scene.removeItem(self._inline_text_item)
        self._inline_text_item = None
        self._inline_text_uid = None
        if uid is not None:
            self.inline_text_changed.emit(uid, plain, html)

    def shutdown_renderer(self) -> None:
        """Stop the background PDFium render thread cleanly."""
        self._spray_timer.stop()
        self._smooth_zoom_timer.stop()
        self._hd_refine_timer.stop()
        self._hd_request_timer.stop()
        self._pan_hd_timer.stop()
        self._hires_idle_timer.stop()
        self._hover_fovea_timer.stop()
        self._settle_lookahead_timer.stop()
        self._burst_settle_timer.stop()
        self._pending_hd_target = None
        self._pending_hd_burst_target = None
        self._wheel_in_times.clear()
        self._pdf_renderer.shutdown()

    def _on_hd_viewport_ready(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: object,
        img: object,
    ) -> None:
        if self._page_item is None or not isinstance(rect, QRectF) or not isinstance(img, QImage):
            return
        self._page_item.apply_hd_viewport(
            gen,
            doc_key,
            source_page_index,
            zoom,
            rect,
            img,
            current_view_zoom=self._zoom_factor,
        )

    def _on_hd_draft_ready(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: object,
        img: object,
    ) -> None:
        if self._page_item is None or not isinstance(rect, QRectF) or not isinstance(img, QImage):
            return
        self._page_item.apply_hd_draft(gen, doc_key, source_page_index, zoom, rect, img)

    def _on_speculative_ready(
        self,
        _gen: int,
        doc_key: str,
        source_page_index: int,
        zoom: float,
        rect: object,
        img: object,
        cache_bucket: str,
    ) -> None:
        if self._page_item is None or not isinstance(rect, QRectF) or not isinstance(img, QImage):
            return
        stored = self._page_item.apply_speculative_patch(
            doc_key, source_page_index, zoom, rect, img, cache_bucket=cache_bucket
        )
        if not stored:
            return
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        if not rect.intersects(vis):
            return
        z_cur = max(MIN_ZOOM, self._zoom_factor)
        if cache_bucket == "fovea":
            if _FOVEA_PAINT_MIN_RATIO * z_cur <= zoom <= _FOVEA_PAINT_MAX_RATIO * z_cur:
                self._page_item.update(rect.intersected(vis))
        elif 0.45 * z_cur <= zoom <= _HD_CACHE_ZOOM_MAX_RATIO * z_cur:
            self._page_item.update(rect.intersected(vis))

    def _on_full_page_hires_ready(
        self,
        gen: int,
        doc_key: str,
        source_page_index: int,
        scale: float,
        img: object,
    ) -> None:
        if self._page_item is None or not isinstance(img, QImage):
            return
        self._page_item.apply_full_page_hires(gen, doc_key, source_page_index, scale, img)

    def _start_idle_hires(self) -> None:
        if self._page_item is None or self._smooth_zoom_timer.isActive():
            return
        if self._pdf_renderer.is_busy():
            self._hires_idle_timer.start(200)
            return
        self._page_item.request_full_page_hires()

    def _can_prebake_fovea(self) -> bool:
        """Return True when canvas is idle and safe for speculative fovea pre-baking."""
        if self._page_item is None or self._page_item._renderer is None:
            return False
        if self._page_item._pdf_bytes is None and self._page_item._doc_path is None:
            return False
        if self._page_item._interactive_zooming or self._smooth_zoom_timer.isActive():
            return False
        return not (
            self._middle_panning
            or self._painting_active
            or self._pencil_drawing
            or self._shape_dragging
            or self._highlight_drawing
            or self._native_area_dragging
            or self._has_active_overlay_drag()
        )

    def _current_cursor_vp_pos(self) -> QPointF | None:
        """Return cursor position in viewport coordinates when inside viewport bounds."""
        vp_rect = QRectF(self.viewport().rect())
        if self._last_cursor_vp_pos is not None and vp_rect.contains(self._last_cursor_vp_pos):
            return QPointF(self._last_cursor_vp_pos)
        local = self.viewport().mapFromGlobal(QCursor.pos())
        if self.viewport().rect().contains(local):
            return QPointF(local)
        return None

    def _fovea_patch_rect(
        self,
        anchor_scene: QPointF,
        target_zoom: float,
        dpr: float,
        target_px_w: int,
        target_px_h: int,
    ) -> QRectF:
        """Build a bounded cursor-centered scene rect targeting ``(target_px_w, target_px_h)``."""
        if self._page_item is None:
            return QRectF()
        vp_rect = self.viewport().rect()
        vp_px_w = max(1, round(vp_rect.width() * dpr))
        vp_px_h = max(1, round(vp_rect.height() * dpr))
        pw = min(MAX_VIEWPORT_BITMAP_SIDE - 4, max(768, min(target_px_w, vp_px_w)))
        ph = min(MAX_VIEWPORT_BITMAP_SIDE - 4, max(768, min(target_px_h, vp_px_h)))
        eff_scale = max(0.05, float(target_zoom) * max(1.0, float(dpr)))
        scene_w = pw / eff_scale
        scene_h = ph / eff_scale
        raw_rect = QRectF(
            float(anchor_scene.x()) - scene_w * 0.5,
            float(anchor_scene.y()) - scene_h * 0.5,
            scene_w,
            scene_h,
        )
        return raw_rect.intersected(self._page_item.boundingRect())

    def _submit_speculative_patch(
        self,
        target_zoom: float,
        clip_rect: QRectF,
        *,
        dpr: float,
        priority: RenderPriority,
        cache_bucket: str,
        slot_tag: str,
    ) -> bool:
        if self._page_item is None or self._page_item._renderer is None or clip_rect.isEmpty():
            return False
        bounds = self._page_item.boundingRect()
        req = ViewportRenderRequest(
            generation=0,
            doc_key=self._page_item._doc_key,
            pdf_bytes=self._page_item._pdf_bytes,
            doc_path=self._page_item._doc_path,
            source_page_index=self._page_item._source_page_index,
            rotation_delta=self._page_item._page_rotation_delta,
            page_width_pt=float(bounds.width()),
            page_height_pt=float(bounds.height()),
            zoom=max(MIN_ZOOM, min(MAX_ZOOM, float(target_zoom))),
            dpr=max(1.0, float(dpr)),
            clip_scene_rect=QRectF(clip_rect),
            draft=False,
            aa_clip_scene_rect=None,
            priority=priority,
            speculative=True,
            cache_bucket=cache_bucket,
            slot_tag=slot_tag,
        )
        self._pdf_renderer.submit_speculative(req)
        return True

    def _enqueue_fovea_pair(
        self,
        vp_pos: QPointF,
        *,
        priority: RenderPriority,
        near_tag: str,
        far_tag: str,
    ) -> int:
        """Enqueue cursor-centered 2.5x (1280x960) and 5.5x (1024x1024) fovea pre-bakes."""
        if self._page_item is None:
            return 0
        inv_t, ok = self.viewportTransform().inverted()
        anchor_scene = inv_t.map(vp_pos) if ok else self.mapToScene(vp_pos.toPoint())
        if not self._page_item.boundingRect().contains(anchor_scene):
            return 0
        z0 = max(MIN_ZOOM, self._zoom_factor)
        dpr = self._viewport_dpr()
        queued = 0
        tiers = (
            (min(MAX_ZOOM, z0 * 2.5), 1280, 960, near_tag),
            (min(MAX_ZOOM, z0 * 5.5), 1024, 1024, far_tag),
        )
        for z_tier, px_w, px_h, tag in tiers:
            if z_tier <= z0 * 1.08:
                continue
            if self._page_item.hires_covers_zoom(z_tier, dpr):
                continue
            patch_rect = self._fovea_patch_rect(anchor_scene, z_tier, dpr, px_w, px_h)
            if patch_rect.isEmpty() or patch_rect.width() < 0.25 or patch_rect.height() < 0.25:
                continue
            if self._page_item.is_region_cached(z_tier, patch_rect):
                continue
            if self._submit_speculative_patch(
                z_tier,
                patch_rect,
                dpr=dpr,
                priority=priority,
                cache_bucket="fovea",
                slot_tag=tag,
            ):
                queued += 1
        return queued

    def _schedule_ctrl_fovea_prebake(self) -> int:
        """Immediately pre-bake cursor fovea tiers when the user presses Ctrl before scrolling."""
        if not self._can_prebake_fovea():
            return 0
        vp_pos = self._current_cursor_vp_pos()
        if vp_pos is None:
            return 0
        self._hover_fovea_timer.stop()
        return self._enqueue_fovea_pair(
            vp_pos,
            priority=RenderPriority.CTRL_PREBAKE,
            near_tag="ctrl_near",
            far_tag="ctrl_far",
        )

    def _on_hover_fovea_timeout(self) -> None:
        if not self._can_prebake_fovea():
            return
        if self._pdf_renderer.has_active_interactive_or_ctrl():
            return
        vp_pos = self._last_cursor_vp_pos
        if vp_pos is None or not QRectF(self.viewport().rect()).contains(vp_pos):
            return
        self._last_hover_baked_vp_pos = QPointF(vp_pos)
        self._last_hover_baked_zoom = self._zoom_factor
        self._enqueue_fovea_pair(
            vp_pos,
            priority=RenderPriority.HOVER_FOVEA,
            near_tag="hover_near",
            far_tag="hover_far",
        )

    def _on_settle_lookahead_timeout(self) -> None:
        if not self._can_prebake_fovea() or self._page_item is None:
            return
        if self._pdf_renderer.has_active_interactive_or_ctrl():
            return
        z0 = max(MIN_ZOOM, self._zoom_factor)
        dpr = self._viewport_dpr()
        bounds = self._page_item.boundingRect()
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        clipped_vis = vis.intersected(bounds)
        if clipped_vis.isEmpty():
            return

        # 1. Zoom-in fovea (2.5x, 1280x960 px around cursor or viewport center)
        vp_pos = self._current_cursor_vp_pos()
        if vp_pos is not None:
            inv_t, ok = self.viewportTransform().inverted()
            anchor_scene = inv_t.map(vp_pos) if ok else self.mapToScene(vp_pos.toPoint())
            if not bounds.contains(anchor_scene):
                anchor_scene = clipped_vis.center()
        else:
            anchor_scene = clipped_vis.center()

        z_in = min(MAX_ZOOM, z0 * 2.5)
        if z_in > z0 * 1.08 and not self._page_item.hires_covers_zoom(z_in, dpr):
            in_rect = self._fovea_patch_rect(anchor_scene, z_in, dpr, 1280, 960)
            if (
                not in_rect.isEmpty()
                and in_rect.width() >= 0.25
                and in_rect.height() >= 0.25
                and not self._page_item.is_region_cached(z_in, in_rect)
            ):
                self._submit_speculative_patch(
                    z_in,
                    in_rect,
                    dpr=dpr,
                    priority=RenderPriority.SETTLE_LOOKAHEAD,
                    cache_bucket="fovea",
                    slot_tag="settle_in",
                )

        # 2. Zoom-out ring (0.5x, 2x wider scene rect around viewport center -> cache_bucket="vp")
        z_out = max(MIN_ZOOM, z0 * 0.5)
        if z_out < z0 * 0.92 and not self._page_item.hires_covers_zoom(z_out, dpr):
            vp_rect = self.viewport().rect()
            out_w = max(1.0, float(vp_rect.width())) / z_out
            out_h = max(1.0, float(vp_rect.height())) / z_out
            center = vis.center()
            out_rect = QRectF(
                center.x() - out_w * 0.5,
                center.y() - out_h * 0.5,
                out_w,
                out_h,
            ).intersected(bounds)
            if not out_rect.isEmpty():
                out_rect = self._page_item._compute_settled_overscan_rect(out_rect, z_out, dpr)
            if (
                not out_rect.isEmpty()
                and out_rect.width() >= 0.25
                and out_rect.height() >= 0.25
                and not self._page_item.is_region_cached(z_out, out_rect)
            ):
                self._submit_speculative_patch(
                    z_out,
                    out_rect,
                    dpr=dpr,
                    priority=RenderPriority.SETTLE_LOOKAHEAD,
                    cache_bucket="vp",
                    slot_tag="settle_out",
                )

    def set_page(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        cache: PdfTileCache,
        *,
        doc_path: Path | None = None,
        source_page_index: int | None = None,
        page_rotation: int = 0,
        page_rotation_delta: int = 0,
    ) -> None:
        """Display ``page`` using cached overview + async PDFium HD viewport renderer."""
        self._smooth_zoom_timer.stop()
        self._hd_refine_timer.stop()
        self._hd_request_timer.stop()
        self._pan_hd_timer.stop()
        self._hires_idle_timer.stop()
        self._hover_fovea_timer.stop()
        self._settle_lookahead_timer.stop()
        self._burst_settle_timer.stop()
        self._pending_hd_target = None
        self._pending_hd_burst_target = None
        self._smooth_target_zoom = None
        self._smooth_anchor_scene = None
        self._smooth_anchor_vp = None
        self._last_zoom_anchor_scene = None
        self._wheel_in_times.clear()
        self._last_hover_baked_vp_pos = None
        self._last_hover_baked_zoom = 0.0
        self._pdf_renderer.cancel_pending_viewport()
        self._pdf_renderer.cancel_speculative()
        self.finish_inline_text_edit()
        self.cancel_draft()
        self.clear_overlays()
        if self._page_item is not None:
            self._page_item.clear_buffers()
            self._scene.removeItem(self._page_item)
            self._page_item = None

        self._current_page_number = page_index + 1
        self._page_item = TiledPageItem(
            page,
            doc_key,
            page_index,
            cache,
            doc_path=doc_path,
            source_page_index=source_page_index,
            page_rotation=page_rotation,
            page_rotation_delta=page_rotation_delta,
            viewport_renderer=self._pdf_renderer,
        )
        self._scene.addItem(self._page_item)
        rect = self._page_item.boundingRect()
        # Generous overscroll padding prevents scrollbar clamp jumps when zooming from fit-page
        margin = max(180.0, 0.35 * max(rect.width(), rect.height()))
        self._scene.setSceneRect(rect.adjusted(-margin, -margin, margin, margin))
        self._init_paint_layer(rect.width(), rect.height())
        self._request_hd_for_current_view()
        # Schedule L1 full-page Hi-Res on idle so it never starves initial paint or first zoom
        self._hires_idle_timer.start(300)
        self.viewport().update()

    def clear_page(self) -> None:
        """Remove current page and all overlays from the scene."""
        self._spray_timer.stop()
        self._smooth_zoom_timer.stop()
        self._hd_refine_timer.stop()
        self._hires_idle_timer.stop()
        self._hd_request_timer.stop()
        self._pan_hd_timer.stop()
        self._hover_fovea_timer.stop()
        self._settle_lookahead_timer.stop()
        self._burst_settle_timer.stop()
        self._pending_hd_target = None
        self._pending_hd_burst_target = None
        self._smooth_target_zoom = None
        self._smooth_anchor_scene = None
        self._smooth_anchor_vp = None
        self._last_zoom_anchor_scene = None
        self._wheel_in_times.clear()
        self._last_cursor_vp_pos = None
        self._last_hover_baked_vp_pos = None
        self._last_hover_baked_zoom = 0.0
        self._pdf_renderer.cancel_pending_viewport()
        self._pdf_renderer.cancel_speculative()
        self.cancel_draft()
        self.clear_overlays()
        if self._paint_item is not None:
            self._scene.removeItem(self._paint_item)
            self._paint_item = None
        if self._brush_cursor_item is not None:
            self._scene.removeItem(self._brush_cursor_item)
            self._brush_cursor_item = None
        self._paint_strokes.clear()
        self._paint_page_size = None
        self._paint_pre_stroke_strokes = None
        if self._page_item is not None:
            doc_key = self._page_item._doc_key
            self._page_item.clear_buffers()
            self._pdf_renderer.invalidate_doc(doc_key)
            self._scene.removeItem(self._page_item)
            self._page_item = None
        self._scene.setSceneRect(QRectF())
        self.viewport().update()

    # ------------------------------------------------------------------
    # Resolution-independent MS Paint vector layer (8 brushes + Eraser)
    # ------------------------------------------------------------------

    @staticmethod
    def _is_paint_mode(mode: ViewerMode) -> bool:
        return mode in (
            ViewerMode.PENCIL,
            ViewerMode.PEN,
            ViewerMode.FINELINER,
            ViewerMode.BRUSH,
            ViewerMode.CRAYON,
            ViewerMode.WATERCOLOR,
            ViewerMode.MARKER,
            ViewerMode.SPRAY,
            ViewerMode.ERASER,
        )

    def _alloc_paint_uid(self) -> int:
        uid = self._paint_next_uid
        self._paint_next_uid += 1
        return uid

    def _init_paint_layer(self, page_w: float, page_h: float) -> None:
        if self._paint_item is not None:
            self._scene.removeItem(self._paint_item)
            self._paint_item = None
        self._paint_strokes = []
        self._paint_active_samples = []
        self._paint_active_dots = []
        self._paint_pre_stroke_strokes = None
        self._paint_page_size = (float(page_w), float(page_h))
        self._paint_item = _PaintLayerItem(page_w, page_h)
        self._scene.addItem(self._paint_item)

    def _update_brush_cursor(self, scene_pt: QPointF | None) -> None:
        if scene_pt is None or not self._is_paint_mode(self._mode):
            if self._brush_cursor_item is not None:
                self._brush_cursor_item.setVisible(False)
            return
        if self._brush_cursor_item is None:
            ring = QGraphicsEllipseItem()
            pen = QPen(QColor(30, 82, 142, 200), 1.1)
            pen.setCosmetic(True)
            ring.setPen(pen)
            ring.setBrush(Qt.BrushStyle.NoBrush)
            ring.setZValue(950.0)
            ring.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._scene.addItem(ring)
            self._brush_cursor_item = ring
        st = self.get_paint_style(self._mode)
        w_pt = ui_size_to_pt(float(st["width"]))  # type: ignore[arg-type]
        diam = w_pt * (1.8 if self._mode is ViewerMode.SPRAY else 1.0)
        rad = max(0.05, diam * 0.5)
        self._brush_cursor_item.setRect(
            scene_pt.x() - rad, scene_pt.y() - rad, rad * 2.0, rad * 2.0
        )
        self._brush_cursor_item.setVisible(True)

    def _current_active_stroke(self) -> PaintStroke | None:
        if not self._painting_active:
            return None
        st = self.get_paint_style(self._mode)
        raw_color = st["color"]
        color_rgb = (
            float(raw_color[0]),  # type: ignore[index]
            float(raw_color[1]),  # type: ignore[index]
            float(raw_color[2]),  # type: ignore[index]
        )
        width_pt = ui_size_to_pt(float(st["width"]))  # type: ignore[arg-type]
        opacity = float(st["opacity"])  # type: ignore[arg-type]
        if self._mode is ViewerMode.SPRAY:
            if not self._paint_active_dots:
                return None
            return PaintStroke(
                uid=0,
                tool="spray",
                color=color_rgb,
                width_pt=width_pt,
                opacity=opacity,
                dots=tuple(self._paint_active_dots),
                seed=self._paint_active_seed,
            )
        if not self._paint_active_samples:
            return None
        return PaintStroke(
            uid=0,
            tool=self._mode.value,
            color=color_rgb,
            width_pt=width_pt,
            opacity=opacity,
            samples=tuple(self._paint_active_samples),
            seed=self._paint_active_seed,
        )

    def _on_spray_hold_tick(self) -> None:
        if not self._painting_active or self._mode is not ViewerMode.SPRAY:
            self._spray_timer.stop()
            return
        if self._paint_last_pt is None:
            return
        st = self.get_paint_style(ViewerMode.SPRAY)
        w_pt = ui_size_to_pt(float(st["width"]))  # type: ignore[arg-type]
        opacity = float(st["opacity"])  # type: ignore[arg-type]
        new_dots = generate_spray_dots(
            self._paint_last_pt.x,
            self._paint_last_pt.y,
            w_pt,
            opacity,
            self._spray_rng,
            count=max(4, round(6 + w_pt * 1.4)),
        )
        self._paint_active_dots.extend(new_dots)
        if self._paint_item is not None:
            self._paint_item.set_strokes(
                self._paint_strokes, active=self._current_active_stroke()
            )

    def get_paint_strokes(self) -> tuple[PaintStroke, ...]:
        """Return immutable tuple of current page's vector freehand strokes."""
        return tuple(self._paint_strokes)

    def load_paint_strokes(
        self,
        strokes: Sequence[PaintStroke],
        legacy_png: bytes | None = None,
    ) -> None:
        """Load vector strokes (and optional legacy raster PNG) into the paint layer."""
        self._paint_strokes = list(strokes)
        if self._paint_strokes:
            max_uid = max(s.uid for s in self._paint_strokes)
            self._paint_next_uid = max(self._paint_next_uid, max_uid + 1)
        if self._paint_item is not None:
            legacy_img: QImage | None = None
            if legacy_png and not strokes:
                loaded = QImage()
                if loaded.loadFromData(legacy_png, "PNG"):
                    legacy_img = loaded.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            self._paint_item.set_legacy_raster(legacy_img)
            self._paint_item.set_strokes(self._paint_strokes, active=None)

    def load_paint_layer(self, png_bytes: bytes | None) -> None:
        """Load legacy PNG bytes into the paint layer when no vector strokes exist."""
        if self._paint_item is None:
            return
        if not png_bytes:
            self._paint_item.set_legacy_raster(None)
            return
        loaded = QImage()
        if loaded.loadFromData(png_bytes, "PNG"):
            self._paint_item.set_legacy_raster(
                loaded.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            )

    def export_paint_layer_png(self) -> bytes | None:
        """Render current vector freehand strokes to PNG bytes, or ``None`` if empty."""
        if self._paint_page_size is None or not self._paint_strokes:
            return None
        return render_strokes_to_png(
            self._paint_strokes, self._paint_page_size[0], self._paint_page_size[1]
        )

    def get_paint_style(self, mode: ViewerMode | None = None) -> dict[str, object]:
        key = (mode or self._mode).value
        if key not in self._paint_styles:
            key = "pen"
        return dict(self._paint_styles[key])

    def set_paint_style(
        self,
        *,
        mode: ViewerMode | None = None,
        color: tuple[float, float, float] | None = None,
        width: float | None = None,
        opacity: float | None = None,
    ) -> None:
        key = (mode or self._mode).value
        if key not in self._paint_styles:
            key = "pen"
        st = self._paint_styles[key]
        if color is not None:
            st["color"] = (float(color[0]), float(color[1]), float(color[2]))
        if width is not None:
            st["width"] = max(0.2, min(120.0, float(width)))
        if opacity is not None:
            st["opacity"] = max(0.05, min(1.0, float(opacity)))

    def _paint_segment(
        self,
        p0: Point2D,
        p1: Point2D,
        mode: ViewerMode,
        *,
        dt: float | None = None,
    ) -> None:
        if self._paint_item is None:
            return
        st = self.get_paint_style(mode)
        raw_color = st["color"]
        color_rgb = (
            float(raw_color[0]),  # type: ignore[index]
            float(raw_color[1]),  # type: ignore[index]
            float(raw_color[2]),  # type: ignore[index]
        )
        width_pt = ui_size_to_pt(float(st["width"]))  # type: ignore[arg-type]
        opacity = float(st["opacity"])  # type: ignore[arg-type]

        if mode is ViewerMode.ERASER:
            updated, changed = erase_strokes_along_segment(
                self._paint_strokes,
                p0,
                p1,
                radius_pt=max(0.2, width_pt * 0.5),
                next_uid_fn=self._alloc_paint_uid,
            )
            if changed:
                self._paint_strokes = updated
                self._paint_eraser_dirty = True
                self._paint_item.set_strokes(self._paint_strokes, active=None)
            return

        if mode is ViewerMode.SPRAY:
            dist = math.hypot(p1.x - p0.x, p1.y - p0.y)
            steps = max(1, int(dist / max(0.5, width_pt * 0.35)))
            dots: list[SprayDot] = []
            for i in range(steps + 1):
                t = i / steps
                cx = p0.x + (p1.x - p0.x) * t
                cy = p0.y + (p1.y - p0.y) * t
                dots.extend(
                    generate_spray_dots(
                        cx, cy, width_pt, opacity, self._spray_rng, max(5, round(6 + width_pt))
                    )
                )
            if self._painting_active:
                self._paint_active_dots.extend(dots)
                self._paint_item.set_strokes(
                    self._paint_strokes, active=self._current_active_stroke()
                )
            else:
                self._paint_strokes.append(
                    PaintStroke(
                        uid=self._alloc_paint_uid(),
                        tool="spray",
                        color=color_rgb,
                        width_pt=width_pt,
                        opacity=opacity,
                        dots=tuple(dots),
                        seed=self._spray_rng.randint(1, 2_000_000_000),
                    )
                )
                self._paint_item.set_strokes(self._paint_strokes, active=None)
            return

        now = time.perf_counter()
        dt_val = max(0.004, float(dt)) if dt is not None else (1.0 / 60.0)
        dist_pt = math.hypot(p1.x - p0.x, p1.y - p0.y)
        speed = dist_pt / dt_val
        if self._painting_active:
            t_rel = now - self._paint_active_start_time
            if not self._paint_active_samples:
                self._paint_active_samples.append(StrokeSample(p0.x, p0.y, t_rel, speed))
            if dist_pt > 0.01 or len(self._paint_active_samples) == 1:
                self._paint_active_samples.append(StrokeSample(p1.x, p1.y, t_rel, speed))
            self._paint_item.set_strokes(
                self._paint_strokes, active=self._current_active_stroke()
            )
        else:
            self._paint_strokes.append(
                PaintStroke(
                    uid=self._alloc_paint_uid(),
                    tool=mode.value,
                    color=color_rgb,
                    width_pt=width_pt,
                    opacity=opacity,
                    samples=(
                        StrokeSample(p0.x, p0.y, 0.0, speed),
                        StrokeSample(p1.x, p1.y, dt_val, speed),
                    ),
                    seed=self._spray_rng.randint(1, 2_000_000_000),
                )
            )
            self._paint_item.set_strokes(self._paint_strokes, active=None)

    def set_mode(self, mode: ViewerMode) -> None:
        """Switch active tool mode and update cursor/drag behavior."""
        if mode != self._mode:
            self.cancel_draft()
            self._abort_active_paint_stroke()
        self._mode = mode
        if not self._is_paint_mode(mode):
            self._update_brush_cursor(None)
        self._apply_mode_cursor()

    def set_calibration(self, calibration: ScaleCalibration) -> None:
        """Update active scale calibration used for newly created measurements."""
        self._calibration = calibration

    def set_unit(self, unit: MeasureUnit) -> None:
        """Update active display unit used for newly created measurements."""
        self._unit = unit

    def set_highlight_defaults(
        self,
        *,
        color: tuple[float, float, float] | None = None,
        width: float | None = None,
        opacity: float | None = None,
    ) -> None:
        """Update default color, stroke thickness, and opacity for new highlighter strokes."""
        if color is not None:
            self._highlight_color = color
        if width is not None:
            self._highlight_width = max(2.0, min(60.0, float(width)))
        if opacity is not None:
            self._highlight_opacity = max(0.05, min(0.95, float(opacity)))

    def set_regular_polygon_sides(self, sides: int) -> None:
        """Set number of sides used when drawing ``ViewerMode.REGULAR_POLYGON``."""
        self._polygon_sides = max(3, min(24, int(sides)))

    def set_active_custom_shape(self, shape: CustomShapeDefinition | None) -> None:
        """Set the active custom shape used by ``ViewerMode.CUSTOM_SHAPE``."""
        self._active_custom_shape = shape

    def set_tool_styles(self, styles: dict[str, dict[str, object]]) -> None:
        """Merge persisted per-category default tool styles."""
        for cat, values in styles.items():
            if isinstance(values, dict):
                self._tool_styles.setdefault(cat, {}).update(values)

    def get_tool_styles(self) -> dict[str, dict[str, object]]:
        """Return a shallow copy of current per-category default tool styles."""
        return {k: dict(v) for k, v in self._tool_styles.items()}

    def update_tool_style_from_spec(self, spec: AnnotationSpec) -> None:
        """Remember style attributes from an edited annotation for future items."""
        if spec.kind in (AnnotationKind.LINE, AnnotationKind.ARROW, AnnotationKind.POLYLINE):
            self._tool_styles["line"] = {
                "color": list(spec.color),
                "line_width": spec.line_width,
                "line_style": spec.line_style.value,
                "opacity": spec.opacity,
            }
        elif spec.kind in (
            AnnotationKind.RECT,
            AnnotationKind.ELLIPSE,
            AnnotationKind.POLYGON,
            AnnotationKind.CLOUD,
        ):
            self._tool_styles["shape"] = {
                "color": list(spec.color),
                "fill_color": list(spec.fill_color) if spec.fill_color else None,
                "bg_opacity": spec.bg_opacity,
                "line_width": spec.line_width,
                "line_style": spec.line_style.value,
                "opacity": spec.opacity,
            }
        elif spec.kind is AnnotationKind.PENCIL:
            self._tool_styles["pencil"] = {
                "color": list(spec.color),
                "line_width": spec.line_width,
                "opacity": spec.opacity,
            }
        elif spec.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH):
            self._tool_styles["markup"] = {
                "color": list(spec.color),
                "line_width": spec.line_width,
                "opacity": spec.opacity,
            }
        elif spec.kind in (AnnotationKind.TEXT, AnnotationKind.TYPEWRITER, AnnotationKind.CALLOUT):
            self._tool_styles["text"] = {
                "color": list(spec.color),
                "fill_color": list(spec.fill_color) if spec.fill_color else [1.0, 1.0, 0.92],
                "bg_opacity": spec.bg_opacity,
                "font_size": spec.font_size,
                "opacity": spec.opacity,
            }

    def _style_color(
        self, cat: str, key: str, fallback: tuple[float, float, float]
    ) -> tuple[float, float, float]:
        raw = self._tool_styles.get(cat, {}).get(key)
        if isinstance(raw, (list, tuple)) and len(raw) == 3:
            return (float(raw[0]), float(raw[1]), float(raw[2]))
        return fallback

    def _style_float(self, cat: str, key: str, fallback: float) -> float:
        raw = self._tool_styles.get(cat, {}).get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw)
        return fallback

    def _style_line_style(self, cat: str) -> LineStyle:
        raw = self._tool_styles.get(cat, {}).get("line_style", "solid")
        if isinstance(raw, LineStyle):
            return raw
        try:
            return LineStyle(str(raw))
        except ValueError:
            return LineStyle.SOLID

    # ------------------------------------------------------------------
    # Zoom & fit controls (anchored, no jump, zero partial-rect glitch)
    # ------------------------------------------------------------------

    def _viewport_dpr(self) -> float:
        return max(1.0, float(self.viewport().devicePixelRatioF()))

    def _predicted_visible_rect(
        self,
        target_zoom: float,
        anchor_scene: QPointF,
        anchor_vp: QPointF,
    ) -> QRectF:
        z = max(MIN_ZOOM, min(MAX_ZOOM, float(target_zoom)))
        vp_rect = self.viewport().rect()
        vp_w = max(1.0, float(vp_rect.width()))
        vp_h = max(1.0, float(vp_rect.height()))
        left = float(anchor_scene.x()) - float(anchor_vp.x()) / z
        top = float(anchor_scene.y()) - float(anchor_vp.y()) / z
        return QRectF(left, top, vp_w / z, vp_h / z)

    def _dispatch_coalesced_hd(self) -> None:
        pending = self._pending_hd_target
        burst_meta = self._pending_hd_burst_target
        if pending is None or self._page_item is None:
            return
        self._pending_hd_target = None
        self._pending_hd_burst_target = None
        target, pred_rect = pending
        anchor_scene = burst_meta[1] if burst_meta is not None else None
        # During rapid zoom-in bursts, let an already-running leapfrog render finish instead
        # of churning the queue on every intermediate notch.
        is_leapfrog = burst_meta is not None and target > burst_meta[0] * 1.01
        if (
            is_leapfrog
            and burst_meta is not None
            and self._page_item.has_matching_inflight(
                burst_meta[0],
                pred_rect,
                anchor_scene=anchor_scene,
                allow_leapfrog=True,
            )
        ):
            return
        self._smooth_last_hd_zoom = target
        self._request_hd_for_current_view(
            target_zoom=target,
            visible_rect=pred_rect,
            allow_draft=False if is_leapfrog else None,
            anchor_scene=anchor_scene,
        )

    def _on_pan_hd_timeout(self) -> None:
        if self._page_item is None or self._smooth_zoom_timer.isActive():
            return
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        dpr = self._viewport_dpr()
        allow_draft = self._page_item.should_allow_smooth_draft(self._zoom_factor, vis, dpr)
        # Settled request_hd_viewport automatically adds bounded 11% overscan
        self._request_hd_for_current_view(visible_rect=vis, allow_draft=allow_draft)

    def _request_hd_for_current_view(
        self,
        *,
        target_zoom: float | None = None,
        visible_rect: QRectF | None = None,
        allow_draft: bool | None = None,
        anchor_scene: QPointF | None = None,
    ) -> None:
        if self._page_item is None:
            return
        z = self._zoom_factor if target_zoom is None else target_zoom
        rect = (
            visible_rect
            if visible_rect is not None
            else self.mapToScene(self.viewport().rect()).boundingRect()
        )
        self._page_item._pending_allow_draft = allow_draft
        self._page_item._pending_burst_anchor = anchor_scene
        try:
            self._page_item.request_hd_viewport(z, rect, dpr=self._viewport_dpr())
        finally:
            self._page_item._pending_allow_draft = None
            self._page_item._pending_burst_anchor = None

    def _refresh_interval_ms(self) -> int:
        scr = self.screen()
        hz = float(scr.refreshRate()) if scr is not None else 60.0
        hz = max(50.0, min(165.0, hz if hz > 10.0 else 60.0))
        return max(7, min(16, round(1000.0 / hz)))

    def _reset_subpixel_offset(self) -> None:
        if abs(self._subpixel_tx) > 1e-6 or abs(self._subpixel_ty) > 1e-6:
            self._subpixel_tx = 0.0
            self._subpixel_ty = 0.0
            self.setTransform(QTransform.fromScale(self._zoom_factor, self._zoom_factor))

    def _on_viewport_scrolled(self, _value: int) -> None:
        if (
            self._updating_transform
            or self._page_item is None
            or self._smooth_zoom_timer.isActive()
        ):
            return
        self._hover_fovea_timer.stop()
        self._settle_lookahead_timer.stop()
        self._burst_settle_timer.stop()
        self._reset_subpixel_offset()
        self._pan_hd_timer.start()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._page_item is not None and not self._smooth_zoom_timer.isActive():
            self._pan_hd_timer.start()

    def begin_interactive_zoom(self) -> None:
        """Enter lag-free interactive scaling mode (e.g. while dragging a zoom slider)."""
        if self._page_item is not None:
            self._page_item.set_interactive_zooming(True)
        self._hd_refine_timer.stop()
        self._hover_fovea_timer.stop()
        self._settle_lookahead_timer.stop()
        self._burst_settle_timer.stop()

    def end_interactive_zoom(self) -> None:
        """Leave interactive zoom mode and render crisp HD content for the final scale."""
        self._hd_refine_timer.stop()
        self._smooth_zoom_timer.stop()
        self._burst_settle_timer.stop()
        self._smooth_target_zoom = None
        self._smooth_anchor_scene = None
        self._smooth_anchor_vp = None
        self._finish_interactive_zoom(force_settle=True)

    def _is_active_zoom_in_burst(self) -> bool:
        """Return True during the short inter-notch window of a rapid Ctrl+Wheel zoom-in burst."""
        if len(self._wheel_in_times) < 2:
            return False
        return (time.perf_counter() - self._wheel_in_times[-1]) < 0.085

    def _ensure_settled_hd_viewport(self, *, force_settle: bool = False) -> None:
        if self._page_item is None or self._page_item._renderer is None:
            return
        dpr = self._viewport_dpr()
        in_burst = (not force_settle) and self._is_active_zoom_in_burst()
        if not self._page_item.hires_covers_zoom(self._zoom_factor, dpr):
            vis_rect = self.mapToScene(self.viewport().rect()).boundingRect()
            clipped_vis = vis_rect.intersected(self._page_item.boundingRect())
            hd_ok = (
                self._page_item._hd_pixmap is not None
                and not self._page_item._hd_pixmap.isNull()
                and self._page_item._rect_contains_with_tol(
                    self._page_item._hd_rect, clipped_vis, self._zoom_factor
                )
                and _HD_CACHE_ZOOM_MIN_RATIO * self._zoom_factor
                <= self._page_item._hd_zoom
                <= _HD_CACHE_ZOOM_MAX_RATIO * self._zoom_factor
            )
            if in_burst and self._page_item.has_matching_inflight(
                self._zoom_factor,
                vis_rect,
                anchor_scene=self._last_zoom_anchor_scene,
                allow_leapfrog=True,
            ):
                # Do NOT clobber an active/queued leapfrog render between 30-35 ms wheel notches;
                # schedule final full-viewport settle once the wheel burst actually pauses.
                self._burst_settle_timer.start()
                return
            if not hd_ok and not self._page_item.has_matching_inflight(
                self._zoom_factor, vis_rect
            ):
                if in_burst:
                    self._burst_settle_timer.start()
                    return
                self._request_hd_for_current_view(
                    target_zoom=self._zoom_factor,
                    visible_rect=vis_rect,
                    allow_draft=False,
                )
        if not in_burst:
            self._settle_lookahead_timer.start()

    def _on_burst_settle_timeout(self) -> None:
        if self._page_item is None or self._smooth_zoom_timer.isActive():
            return
        self._page_item.flush_deferred_hd()
        self._ensure_settled_hd_viewport(force_settle=True)
        self._page_item.update()

    def _finish_interactive_zoom(self, *, force_settle: bool = False) -> None:
        if self._page_item is not None:
            self._page_item.set_interactive_zooming(False)
            self._page_item.flush_deferred_hd()
            self._ensure_settled_hd_viewport(force_settle=force_settle)
            self._page_item.update()
        # Sync handle sizes & UI zoom widgets once smooth animation settles.
        for stamp_item in self._stamp_items.values():
            stamp_item.set_view_zoom(self._zoom_factor)
        for meas_item in self._measurement_items.values():
            meas_item.set_view_zoom(self._zoom_factor)
        for annot_item in self._annotation_items.values():
            annot_item.set_view_zoom(self._zoom_factor)
        for red_item in self._redaction_items.values():
            red_item.set_view_zoom(self._zoom_factor)
        self.zoom_changed.emit(self._zoom_factor)
        self.viewport().update()

    def _on_smooth_zoom_tick(self) -> None:
        target = self._smooth_target_zoom
        if target is None:
            self._smooth_zoom_timer.stop()
            return
        now = time.perf_counter()
        dt = (
            max(0.004, min(0.05, now - self._smooth_last_tick))
            if self._smooth_last_tick
            else 0.016
        )
        self._smooth_last_tick = now
        cur = self._zoom_factor
        diff_ratio = abs(target - cur) / max(cur, 0.01)
        anchor_scene = self._smooth_anchor_scene
        anchor_vp = self._smooth_anchor_vp
        if diff_ratio < 0.015:
            self._smooth_zoom_timer.stop()
            self._smooth_target_zoom = None
            self._smooth_last_tick = 0.0
            self.zoom_at(
                target,
                anchor_vp,
                interactive=True,
                anchor_scene=anchor_scene,
            )
            self._hd_refine_timer.stop()
            if anchor_scene is not None:
                self._last_zoom_anchor_scene = QPointF(anchor_scene)
            self._smooth_anchor_scene = None
            # Immediate 0 ms settle flush (no dead wait after zoom animation ends!)
            self._finish_interactive_zoom()
            return
        # Snappy 8 ms logarithmic micro-ease settles within 1 frame (~16 ms) with zero tail
        alpha = 1.0 - math.exp(-dt / 0.008)
        log_cur = math.log(max(MIN_ZOOM, cur))
        log_tgt = math.log(max(MIN_ZOOM, target))
        next_zoom = math.exp(log_cur + (log_tgt - log_cur) * alpha)
        self.zoom_at(
            next_zoom,
            anchor_vp,
            interactive=True,
            anchor_scene=anchor_scene,
        )

    def zoom_at(
        self,
        factor: float,
        viewport_pos: QPointF | None = None,
        *,
        interactive: bool = False,
        anchor_scene: QPointF | None = None,
    ) -> None:
        """Zoom to ``factor`` keeping the scene point under ``viewport_pos`` pinned sub-pixel."""
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(factor)))
        self._hover_fovea_timer.stop()
        self._settle_lookahead_timer.stop()
        self._burst_settle_timer.stop()
        if not interactive:
            self._smooth_zoom_timer.stop()
            self._smooth_target_zoom = None
            self._smooth_anchor_scene = None
            self._smooth_anchor_vp = None
            self._last_zoom_anchor_scene = None
            self._hd_refine_timer.stop()
            self._hd_request_timer.stop()
            self._pan_hd_timer.stop()
            self._pending_hd_target = None
            self._pending_hd_burst_target = None
            self._wheel_in_times.clear()
            self._pdf_renderer.cancel_speculative()
            if self._page_item is not None:
                self._page_item.set_interactive_zooming(False)
        else:
            self._pan_hd_timer.stop()
            if self._page_item is not None:
                self._page_item.set_interactive_zooming(True)
            if not self._smooth_zoom_timer.isActive():
                self._hd_refine_timer.start()

        vp = self.viewport()
        vp_f = (
            QPointF(viewport_pos)
            if viewport_pos is not None
            else QPointF(vp.rect().center())
        )
        if anchor_scene is not None:
            scene_anchor = QPointF(anchor_scene)
        else:
            inv_t, ok = self.viewportTransform().inverted()
            scene_anchor = inv_t.map(vp_f) if ok else self.mapToScene(vp_f.toPoint())

        prev_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self._updating_transform = True
        hsb = self.horizontalScrollBar()
        vsb = self.verticalScrollBar()
        try:
            self._zoom_factor = clamped
            self.setTransform(QTransform.fromScale(clamped, clamped))
            new_vp_f = self.viewportTransform().map(scene_anchor)
            dx = round(new_vp_f.x() - vp_f.x())
            dy = round(new_vp_f.y() - vp_f.y())
            if dx != 0:
                hsb.setValue(hsb.value() + dx)
            if dy != 0:
                vsb.setValue(vsb.value() + dy)
            # Absorb fractional sub-pixel residual into camera matrix -> 0.000 px anchor error!
            after_scroll = self.viewportTransform().map(scene_anchor)
            sub_x = max(-1.0, min(1.0, vp_f.x() - after_scroll.x()))
            sub_y = max(-1.0, min(1.0, vp_f.y() - after_scroll.y()))
            self._subpixel_tx = sub_x
            self._subpixel_ty = sub_y
            if abs(sub_x) > 1e-4 or abs(sub_y) > 1e-4:
                self.setTransform(QTransform(clamped, 0.0, 0.0, clamped, sub_x, sub_y))
        finally:
            self._updating_transform = False
            self.setTransformationAnchor(prev_anchor)

        if not interactive:
            self.zoom_changed.emit(clamped)
            for stamp_item in self._stamp_items.values():
                stamp_item.set_view_zoom(clamped)
            for meas_item in self._measurement_items.values():
                meas_item.set_view_zoom(clamped)
            for annot_item in self._annotation_items.values():
                annot_item.set_view_zoom(clamped)
            for red_item in self._redaction_items.values():
                red_item.set_view_zoom(clamped)
            self._request_hd_for_current_view(target_zoom=clamped)
        vp.update()

    def set_zoom(self, factor: float) -> None:
        """Set absolute view zoom factor anchored at viewport center."""
        self.zoom_at(factor, None)

    def zoom_in(self) -> None:
        """Increase zoom by :data:`ZOOM_STEP`."""
        self.set_zoom(self._zoom_factor * ZOOM_STEP)

    def zoom_out(self) -> None:
        """Decrease zoom by :data:`ZOOM_STEP`."""
        self.set_zoom(self._zoom_factor / ZOOM_STEP)

    def fit_width(self) -> None:
        """Zoom so the current page width fills the viewport width."""
        if self._page_item is None:
            return
        page_w = self._page_item.boundingRect().width()
        vp_w = max(1, self.viewport().width() - 24)
        if page_w <= 0.0:
            return
        self.set_zoom(vp_w / page_w)
        self._reset_subpixel_offset()
        self.centerOn(self._page_item.boundingRect().center())
        self._request_hd_for_current_view()

    def fit_page(self) -> None:
        """Zoom so the entire current page fits inside the viewport."""
        if self._page_item is None:
            return
        rect = self._page_item.boundingRect()
        vp_w = max(1, self.viewport().width() - 24)
        vp_h = max(1, self.viewport().height() - 24)
        if rect.width() <= 0.0 or rect.height() <= 0.0:
            return
        factor = min(vp_w / rect.width(), vp_h / rect.height())
        self.set_zoom(factor)
        self._reset_subpixel_offset()
        self.centerOn(rect.center())
        self._request_hd_for_current_view()

    # ------------------------------------------------------------------
    # Overlays management (bound by stable UID)
    # ------------------------------------------------------------------

    def add_measurement_overlay(
        self,
        uid: int,
        spec: MeasurementSpec,
        *,
        z_order: int = 0,
        locked: bool = False,
        group_id: int | None = None,
    ) -> None:
        """Add a selectable measurement overlay item bound to ``uid``."""
        self.remove_overlay("measurement", uid)
        item = SelectableMeasurementItem(uid, spec)
        item.set_view_zoom(self._zoom_factor)
        item.setZValue(10.0 + z_order * 0.01)
        item.set_locked(locked)
        item.set_group_id(group_id)
        item.set_interaction_callbacks(self._interaction_callbacks)
        item.spec_changed.connect(self.measurement_changed.emit)
        item.spec_preview.connect(self.measurement_preview.emit)
        item.edit_requested.connect(self.element_edit_requested.emit)
        self._measurement_items[uid] = item
        self._scene.addItem(item)

    def update_measurement_overlay(self, uid: int, spec: MeasurementSpec) -> None:
        """Update an existing measurement overlay in place."""
        item = self._measurement_items.get(uid)
        if item is not None:
            item.update_spec(spec)
        else:
            self.add_measurement_overlay(uid, spec)

    def add_stamp_overlay(
        self,
        uid: int,
        spec: StampSpec,
        *,
        z_order: int = 0,
        locked: bool = False,
        group_id: int | None = None,
    ) -> None:
        """Add a transformable stamp overlay item bound to ``uid``."""
        self.remove_overlay("stamp", uid)
        item = TransformableStampItem(uid, spec)
        item.set_view_zoom(self._zoom_factor)
        item.setZValue(10.0 + z_order * 0.01)
        item.set_locked(locked)
        item.set_group_id(group_id)
        item.set_interaction_callbacks(self._interaction_callbacks)
        item.spec_changed.connect(self.stamp_changed.emit)
        item.edit_requested.connect(self.element_edit_requested.emit)
        self._stamp_items[uid] = item
        self._scene.addItem(item)

    def update_stamp_overlay(self, uid: int, spec: StampSpec) -> None:
        """Update an existing stamp overlay in place."""
        item = self._stamp_items.get(uid)
        if item is not None:
            item.update_spec(spec)
        else:
            self.add_stamp_overlay(uid, spec)

    def add_annotation_overlay(
        self,
        uid: int,
        spec: AnnotationSpec,
        *,
        z_order: int = 0,
        locked: bool = False,
        group_id: int | None = None,
    ) -> None:
        """Add an interactive annotation overlay item bound to ``uid``."""
        self.remove_overlay("annotation", uid)
        item = TransformableAnnotationItem(uid, spec)
        item.set_view_zoom(self._zoom_factor)
        item.setZValue(10.0 + z_order * 0.01)
        item.set_locked(locked)
        item.set_group_id(group_id)
        item.set_interaction_callbacks(self._interaction_callbacks)
        item.spec_changed.connect(self.annotation_changed.emit)
        item.edit_requested.connect(self.element_edit_requested.emit)
        self._annotation_items[uid] = item
        self._scene.addItem(item)

    def update_annotation_overlay(self, uid: int, spec: AnnotationSpec) -> None:
        item = self._annotation_items.get(uid)
        if item is not None:
            item.update_spec(spec)
        else:
            self.add_annotation_overlay(uid, spec)

    def add_redaction_overlay(
        self,
        uid: int,
        spec: RedactionBox,
        *,
        z_order: int = 0,
        locked: bool = False,
        group_id: int | None = None,
    ) -> None:
        """Add an interactive redaction preview item bound to ``uid``."""
        self.remove_overlay("redaction", uid)
        item = TransformableRedactionItem(uid, spec)
        item.set_view_zoom(self._zoom_factor)
        item.setZValue(50.0 + z_order * 0.01)
        item.set_locked(locked)
        item.set_group_id(group_id)
        item.set_interaction_callbacks(self._interaction_callbacks)
        item.spec_changed.connect(self.redaction_changed.emit)
        item.edit_requested.connect(self.element_edit_requested.emit)
        self._redaction_items[uid] = item
        self._scene.addItem(item)

    def update_redaction_overlay(self, uid: int, spec: RedactionBox) -> None:
        item = self._redaction_items.get(uid)
        if item is not None:
            item.update_spec(spec)
        else:
            self.add_redaction_overlay(uid, spec)

    def _get_overlay_item(self, kind: str, uid: int) -> QGraphicsItem | None:
        if kind == "measurement":
            return self._measurement_items.get(uid)
        if kind == "stamp":
            return self._stamp_items.get(uid)
        if kind == "annotation":
            return self._annotation_items.get(uid)
        if kind == "redaction":
            return self._redaction_items.get(uid)
        return None

    def selected_overlay_keys(self) -> list[tuple[str, int]]:
        """Return currently selected overlay ``(kind, uid)`` pairs."""
        keys: list[tuple[str, int]] = []
        for item in self._scene.selectedItems():
            data = item.data(0)
            if (
                isinstance(data, tuple)
                and len(data) == 2
                and isinstance(data[0], str)
                and isinstance(data[1], int)
            ):
                keys.append((data[0], data[1]))
        return keys

    def remove_overlay(self, kind: str, uid: int) -> None:
        """Remove a single overlay item by ``kind`` and ``uid``."""
        item: QGraphicsItem | None
        if kind == "measurement":
            item = self._measurement_items.pop(uid, None)
        elif kind == "stamp":
            item = self._stamp_items.pop(uid, None)
        elif kind == "annotation":
            item = self._annotation_items.pop(uid, None)
        else:
            item = self._redaction_items.pop(uid, None)
        if item is not None:
            self._scene.removeItem(item)

    def clear_overlays(self) -> None:
        """Remove all overlays from the scene."""
        for store in (
            self._measurement_items,
            self._stamp_items,
            self._annotation_items,
            self._redaction_items,
        ):
            for ov in store.values():
                self._scene.removeItem(ov)
            store.clear()

    def select_overlay(self, kind: str, uid: int) -> None:
        """Select a single overlay item programmatically by ``kind`` and ``uid``."""
        self._syncing_selection = True
        try:
            self._scene.clearSelection()
            item = self._get_overlay_item(kind, uid)
            if item is not None:
                item.setSelected(True)
        finally:
            self._syncing_selection = False
        self._ensure_group_siblings_selected()
        keys = self.selected_overlay_keys()
        if (kind, uid) in keys and keys[0] != (kind, uid):
            keys.remove((kind, uid))
            keys.insert(0, (kind, uid))
        self.selection_changed_keys.emit(keys)
        if keys:
            self.element_selected.emit(keys[0][0], keys[0][1])
        else:
            self.selection_cleared.emit()

    def select_overlays(self, keys: Sequence[tuple[str, int]]) -> None:
        """Select multiple overlay items programmatically by ``(kind, uid)`` pairs."""
        self._syncing_selection = True
        try:
            self._scene.clearSelection()
            for kind, uid in keys:
                item = self._get_overlay_item(kind, uid)
                if item is not None:
                    item.setSelected(True)
        finally:
            self._syncing_selection = False
        selected = self.selected_overlay_keys()
        self.selection_changed_keys.emit(selected)
        if selected:
            self.element_selected.emit(selected[0][0], selected[0][1])
        else:
            self.selection_cleared.emit()

    def _ensure_group_siblings_selected(self) -> None:
        selected = self._scene.selectedItems()
        selected_gids: set[int] = set()
        for item in selected:
            gid = getattr(item, "group_id", None)
            if isinstance(gid, int):
                selected_gids.add(gid)
        if not selected_gids:
            return
        self._syncing_selection = True
        try:
            for store in (
                self._measurement_items,
                self._stamp_items,
                self._annotation_items,
                self._redaction_items,
            ):
                for ov in store.values():
                    if getattr(ov, "group_id", None) in selected_gids and not ov.isSelected():
                        ov.setSelected(True)
        finally:
            self._syncing_selection = False

    def _on_scene_selection_changed(self) -> None:
        if self._syncing_selection:
            return
        # Synchronized group selection: selecting one member selects all sharing group_id
        self._ensure_group_siblings_selected()

        keys = self.selected_overlay_keys()
        self.selection_changed_keys.emit(keys)
        if keys:
            self.element_selected.emit(keys[0][0], keys[0][1])
        else:
            self.selection_cleared.emit()

    def _overlay_hit_at(self, vp_pos: QPoint) -> QGraphicsItem | None:
        """Return the topmost live selectable overlay or native item under ``vp_pos``."""
        for raw_item in self.items(vp_pos):
            cur: QGraphicsItem | None = raw_item
            while cur is not None:
                if isinstance(cur, NativeObjectOverlayItem):
                    if self._native_items.get(cur.native_obj.obj_id) is cur:
                        return cur
                    break
                data = cur.data(0)
                if (
                    isinstance(data, tuple)
                    and len(data) == 2
                    and isinstance(data[0], str)
                    and isinstance(data[1], int)
                ):
                    if self._get_overlay_item(data[0], data[1]) is cur:
                        return cur
                    break
                cur = cur.parentItem()
        return None

    def _has_active_overlay_drag(self) -> bool:
        grabber = self._scene.mouseGrabberItem()
        if grabber is not None and callable(getattr(grabber, "cancel_active_interaction", None)):
            return True
        for store in (
            self._measurement_items,
            self._stamp_items,
            self._annotation_items,
            self._redaction_items,
        ):
            for ov in store.values():
                if (
                    getattr(ov, "_dragging_body", False)
                    or getattr(ov, "_active_handle", None) is not None
                    or getattr(ov, "_active_vertex", None) is not None
                    or getattr(ov, "_active_edge", None) is not None
                    or getattr(ov, "_rotating", False)
                ):
                    return True
        return False

    def _abort_active_paint_stroke(self) -> bool:
        if not self._painting_active:
            return False
        self._spray_timer.stop()
        self._painting_active = False
        self._paint_eraser_dirty = False
        self._paint_last_pt = None
        self._paint_active_samples = []
        self._paint_active_dots = []
        if self._paint_pre_stroke_strokes is not None:
            self._paint_strokes = list(self._paint_pre_stroke_strokes)
            self._paint_pre_stroke_strokes = None
        if self._paint_item is not None:
            self._paint_item.set_strokes(self._paint_strokes, active=None)
        return True

    def _switch_to_select_mode(self) -> None:
        if self._mode is ViewerMode.SELECT:
            return
        was_native_area = self._mode in (
            ViewerMode.DETECT_TEXT_AREA,
            ViewerMode.DETECT_OBJECTS_AREA,
        )
        self.set_mode(ViewerMode.SELECT)
        if was_native_area:
            self.native_area_cancelled.emit()
        self.mode_shortcut_requested.emit(ViewerMode.SELECT)

    def _select_and_open_context_menu(
        self,
        hit_item: QGraphicsItem,
        global_pos: QPoint,
    ) -> bool:
        """Switch to SELECT, select ``hit_item`` (preserving multi-selection), and open menu."""
        if isinstance(hit_item, NativeObjectOverlayItem):
            self._switch_to_select_mode()
            if not hit_item.isSelected():
                self._scene.clearSelection()
                hit_item.setSelected(True)
            self._on_native_item_selected(hit_item.native_obj)
            self.viewport().update()
            self.native_object_context_menu_requested.emit(
                global_pos,
                hit_item.native_obj,
            )
            return True

        data = hit_item.data(0)
        if not (
            isinstance(data, tuple)
            and len(data) == 2
            and isinstance(data[0], str)
            and isinstance(data[1], int)
        ):
            return False
        kind, uid = data
        self.finish_inline_text_edit()
        self._switch_to_select_mode()
        was_selected = hit_item.isSelected()
        if not was_selected:
            self.select_overlay(kind, uid)
        else:
            self._ensure_group_siblings_selected()
        keys = self.selected_overlay_keys()
        if (kind, uid) in keys and keys[0] != (kind, uid):
            keys.remove((kind, uid))
            keys.insert(0, (kind, uid))
        if not keys:
            return False
        if was_selected:
            self.element_selected.emit(kind, uid)
        self.viewport().update()
        self.context_menu_requested.emit(global_pos, keys)
        return True

    # ------------------------------------------------------------------
    # Drafting helpers
    # ------------------------------------------------------------------

    def _clear_native_area_preview(self) -> None:
        self._native_area_dragging = False
        self._native_area_origin = None
        if self._native_area_preview_item is not None:
            self._scene.removeItem(self._native_area_preview_item)
            self._native_area_preview_item = None

    def _update_native_area_preview(self, p0: Point2D, p1: Point2D) -> None:
        x0, y0 = min(p0.x, p1.x), min(p0.y, p1.y)
        w, h = max(1.0, abs(p1.x - p0.x)), max(1.0, abs(p1.y - p0.y))
        is_text = self._mode is ViewerMode.DETECT_TEXT_AREA
        accent = QColor(8, 145, 178) if is_text else QColor(37, 99, 235)
        if self._native_area_preview_item is None:
            rect_item = QGraphicsRectItem()
            pen = QPen(accent, 1.8, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            rect_item.setPen(pen)
            rect_item.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), 32)))
            rect_item.setZValue(45.0)
            rect_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._scene.addItem(rect_item)
            self._native_area_preview_item = rect_item
        self._native_area_preview_item.setRect(QRectF(x0, y0, w, h))
        self.show_hud(QPointF(x0, y0), f"{w:.0f} × {h:.0f} pt")

    def _clamp_scene_point_to_page(self, scene_pos: QPointF) -> Point2D | None:
        if self._page_item is None:
            return None
        r = self._page_item.boundingRect()
        cx = max(float(r.left()), min(float(r.right()), float(scene_pos.x())))
        cy = max(float(r.top()), min(float(r.bottom()), float(scene_pos.y())))
        return Point2D(cx, cy)

    def cancel_draft(self) -> None:
        """Discard any in-progress calibration or measurement draft."""
        self._draft_points.clear()
        self._highlight_drawing = False
        self._highlight_snap_ctrl = False
        self._shape_dragging = False
        self._pencil_drawing = False
        self._clear_native_area_preview()
        self._clear_draft_preview()
        self.clear_snap_guides()
        self.hide_hud()

    def cancel_active_interactions(self) -> bool:
        """Abort any active drag/resize/rotate, drafting, or middle-mouse pan."""
        cancelled = False
        grabber = self._scene.mouseGrabberItem()
        if grabber is not None:
            cancel_fn = getattr(grabber, "cancel_active_interaction", None)
            if callable(cancel_fn) and cancel_fn():
                cancelled = True

        for store in (
            self._measurement_items,
            self._stamp_items,
            self._annotation_items,
            self._redaction_items,
        ):
            for ov in store.values():
                if ov.cancel_active_interaction():
                    cancelled = True

        if self._native_area_dragging:
            self._clear_native_area_preview()
            cancelled = True

        if self._mode in (ViewerMode.DETECT_TEXT_AREA, ViewerMode.DETECT_OBJECTS_AREA):
            self._mode = ViewerMode.SELECT
            self._apply_mode_cursor()
            self.native_area_cancelled.emit()
            cancelled = True

        if self._draft_points or self._highlight_drawing:
            self.cancel_draft()
            cancelled = True

        if self._abort_active_paint_stroke():
            cancelled = True

        if not self._is_paint_mode(self._mode):
            self._update_brush_cursor(None)

        if self._middle_panning:
            self._middle_panning = False
            self._middle_pan_last_pos = None
            self._apply_mode_cursor()
            cancelled = True

        self.clear_snap_guides()
        self.hide_hud()
        return cancelled

    def _clear_draft_preview(self) -> None:
        for item in self._draft_preview_items:
            self._scene.removeItem(item)
        self._draft_preview_items.clear()

    def _update_draft_preview(self, cursor_pt: Point2D | None = None) -> None:
        self._clear_draft_preview()
        if not self._draft_points:
            return

        if self._mode in (
            ViewerMode.RECT,
            ViewerMode.SQUARE,
            ViewerMode.ELLIPSE,
            ViewerMode.CIRCLE,
            ViewerMode.REGULAR_POLYGON,
            ViewerMode.CLOUD,
            ViewerMode.CUSTOM_SHAPE,
        ) and cursor_pt is not None:
            p0 = self._draft_points[0]
            dx = cursor_pt.x - p0.x
            dy = cursor_pt.y - p0.y
            if self._mode in (ViewerMode.SQUARE, ViewerMode.CIRCLE):
                side = max(abs(dx), abs(dy))
                dx = side if dx >= 0 else -side
                dy = side if dy >= 0 else -side
            x0, y0 = min(p0.x, p0.x + dx), min(p0.y, p0.y + dy)
            w, h = max(4.0, abs(dx)), max(4.0, abs(dy))
            sc = self._style_color("shape", "color", (0.12, 0.35, 0.85))
            pen = QPen(
                QColor(round(sc[0] * 255), round(sc[1] * 255), round(sc[2] * 255)),
                1.5,
                Qt.PenStyle.DashLine,
            )
            pen.setCosmetic(True)
            if self._mode in (ViewerMode.ELLIPSE, ViewerMode.CIRCLE):
                ep = QPainterPath()
                ep.addEllipse(QRectF(x0, y0, w, h))
                item = QGraphicsPathItem(ep)
                item.setPen(pen)
                item.setZValue(30.0)
                self._scene.addItem(item)
                self._draft_preview_items.append(item)
            elif self._mode is ViewerMode.REGULAR_POLYGON:
                poly = regular_polygon_points(
                    x0 + w * 0.5, y0 + h * 0.5, w * 0.5, h * 0.5, self._polygon_sides
                )
                item_p = QGraphicsPolygonItem(QPolygonF([QPointF(p.x, p.y) for p in poly]))
                item_p.setPen(pen)
                item_p.setZValue(30.0)
                self._scene.addItem(item_p)
                self._draft_preview_items.append(item_p)
            elif self._mode is ViewerMode.CLOUD:
                base = (
                    Point2D(x0, y0),
                    Point2D(x0 + w, y0),
                    Point2D(x0 + w, y0 + h),
                    Point2D(x0, y0 + h),
                )
                cl = build_revision_cloud_points(base)
                item_c = QGraphicsPolygonItem(QPolygonF([QPointF(p.x, p.y) for p in cl]))
                item_c.setPen(pen)
                item_c.setZValue(30.0)
                self._scene.addItem(item_c)
                self._draft_preview_items.append(item_c)
            elif self._mode is ViewerMode.CUSTOM_SHAPE and self._active_custom_shape is not None:
                cs_pts = instantiate_custom_shape_points(
                    self._active_custom_shape.norm_points, x0, y0, w, h
                )
                item_cs = QGraphicsPolygonItem(QPolygonF([QPointF(p.x, p.y) for p in cs_pts]))
                item_cs.setPen(pen)
                item_cs.setZValue(30.0)
                self._scene.addItem(item_cs)
                self._draft_preview_items.append(item_cs)
            else:
                item_r = QGraphicsPolygonItem(
                    QPolygonF(
                        [
                            QPointF(x0, y0),
                            QPointF(x0 + w, y0),
                            QPointF(x0 + w, y0 + h),
                            QPointF(x0, y0 + h),
                        ]
                    )
                )
                item_r.setPen(pen)
                item_r.setZValue(30.0)
                self._scene.addItem(item_r)
                self._draft_preview_items.append(item_r)
            return

        if self._mode is ViewerMode.PENCIL:
            pts = list(self._draft_points)
            if cursor_pt is not None:
                pts.append(cursor_pt)
            if len(pts) >= 2:
                sc = self._style_color("pencil", "color", (0.85, 0.12, 0.12))
                lw = self._style_float("pencil", "line_width", 2.5)
                path = QPainterPath(QPointF(pts[0].x, pts[0].y))
                for pt in pts[1:]:
                    path.lineTo(pt.x, pt.y)
                pen = QPen(
                    QColor(round(sc[0] * 255), round(sc[1] * 255), round(sc[2] * 255)), lw
                )
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                path_item = QGraphicsPathItem(path)
                path_item.setPen(pen)
                path_item.setZValue(30.0)
                self._scene.addItem(path_item)
                self._draft_preview_items.append(path_item)
            return

        if self._mode in (ViewerMode.HIGHLIGHT, ViewerMode.UNDERLINE, ViewerMode.STRIKETHROUGH):
            fr, fg, fb = (round(c * 255) for c in self._highlight_color)
            hl_color = QColor(fr, fg, fb, round(self._highlight_opacity * 255))
            if self._highlight_snap_ctrl and cursor_pt is not None and self._page_item is not None:
                rects = snap_highlight_rects_to_page_text(
                    self._page_item._page, self._draft_points[0], cursor_pt
                )
                for rx, ry, rw, rh in rects:
                    item = QGraphicsPolygonItem(
                        QPolygonF(
                            [
                                QPointF(rx, ry),
                                QPointF(rx + rw, ry),
                                QPointF(rx + rw, ry + rh),
                                QPointF(rx, ry + rh),
                            ]
                        )
                    )
                    item.setPen(Qt.PenStyle.NoPen)
                    item.setBrush(QBrush(hl_color))
                    item.setZValue(30.0)
                    self._scene.addItem(item)
                    self._draft_preview_items.append(item)
                if rects:
                    return
            pts = list(self._draft_points)
            if cursor_pt is not None:
                pts.append(cursor_pt)
            if len(pts) >= 2:
                path = QPainterPath(QPointF(pts[0].x, pts[0].y))
                for pt in pts[1:]:
                    path.lineTo(pt.x, pt.y)
                pen = QPen(hl_color, self._highlight_width, Qt.PenStyle.SolidLine)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                path_item = QGraphicsPathItem(path)
                path_item.setPen(pen)
                path_item.setZValue(30.0)
                self._scene.addItem(path_item)
                self._draft_preview_items.append(path_item)
            return

        color = QColor(15, 110, 200) if self._mode is ViewerMode.CALIBRATE else QColor(215, 30, 30)
        pen = QPen(color, 1.5, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)

        pts = list(self._draft_points)
        if cursor_pt is not None:
            pts.append(cursor_pt)

        if self._mode is ViewerMode.AREA and len(pts) >= 3:
            poly = QPolygonF([QPointF(p.x, p.y) for p in pts])
            poly_item = QGraphicsPolygonItem(poly)
            poly_item.setPen(pen)
            poly_item.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 40)))
            poly_item.setZValue(30.0)
            self._scene.addItem(poly_item)
            self._draft_preview_items.append(poly_item)
        elif len(pts) >= 2:
            path = QPainterPath(QPointF(pts[0].x, pts[0].y))
            for pt in pts[1:]:
                path.lineTo(pt.x, pt.y)
            path_item = QGraphicsPathItem(path)
            path_item.setPen(pen)
            path_item.setZValue(30.0)
            self._scene.addItem(path_item)
            self._draft_preview_items.append(path_item)

        for pt in self._draft_points:
            dot = QGraphicsEllipseItem(pt.x - 3.0, pt.y - 3.0, 6.0, 6.0)
            dot.setBrush(QBrush(color))
            dot_pen = QPen(QColor(255, 255, 255), 1.0)
            dot_pen.setCosmetic(True)
            dot.setPen(dot_pen)
            dot.setZValue(31.0)
            self._scene.addItem(dot)
            self._draft_preview_items.append(dot)

    def _can_finish_multipoint_draft(self) -> bool:
        if self._mode in (ViewerMode.POLYLINE, ViewerMode.POLYLINE_SHAPE):
            return len(self._draft_points) >= 2
        if self._mode in (ViewerMode.AREA, ViewerMode.POLYGON_FREE):
            return len(self._draft_points) >= 3
        return False

    def _finish_draft(self) -> None:
        if self._mode is ViewerMode.POLYLINE and len(self._draft_points) >= 2:
            spec = MeasurementSpec(
                page_number=self._current_page_number,
                kind=MeasurementKind.POLYLINE,
                points=tuple(self._draft_points),
                unit=self._unit,
                calibration=self._calibration,
            )
            self.cancel_draft()
            self.measurement_created.emit(spec)
        elif self._mode is ViewerMode.AREA and len(self._draft_points) >= 3:
            spec = MeasurementSpec(
                page_number=self._current_page_number,
                kind=MeasurementKind.AREA,
                points=tuple(self._draft_points),
                unit=self._unit,
                calibration=self._calibration,
            )
            self.cancel_draft()
            self.measurement_created.emit(spec)
        elif self._mode is ViewerMode.POLYLINE_SHAPE and len(self._draft_points) >= 2:
            spec_pl = AnnotationSpec(
                page_number=self._current_page_number,
                kind=AnnotationKind.POLYLINE,
                points=tuple(self._draft_points),
                color=self._style_color("line", "color", (0.85, 0.12, 0.12)),
                line_width=self._style_float("line", "line_width", 1.8),
                line_style=self._style_line_style("line"),
                opacity=self._style_float("line", "opacity", 1.0),
            )
            self.cancel_draft()
            self.annotation_created.emit(spec_pl)
        elif self._mode is ViewerMode.POLYGON_FREE and len(self._draft_points) >= 3:
            spec_pg = AnnotationSpec(
                page_number=self._current_page_number,
                kind=AnnotationKind.POLYGON,
                points=tuple(self._draft_points),
                color=self._style_color("shape", "color", (0.12, 0.35, 0.85)),
                fill_color=self._style_color("shape", "fill_color", (0.25, 0.55, 0.95)),
                bg_opacity=self._style_float("shape", "bg_opacity", 0.12),
                line_width=self._style_float("shape", "line_width", 1.8),
                line_style=self._style_line_style("shape"),
                opacity=self._style_float("shape", "opacity", 1.0),
            )
            self.cancel_draft()
            self.annotation_created.emit(spec_pg)

    def _scene_point_clamped(self, scene_pos: QPointF) -> Point2D | None:
        if self._page_item is None:
            return None
        rect = self._page_item.boundingRect()
        if not rect.contains(scene_pos):
            return None
        return Point2D(float(scene_pos.x()), float(scene_pos.y()))

    # ------------------------------------------------------------------
    # Qt event overrides
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        """Accept drag operations containing a local PDF file."""
        if extract_dropped_pdf(event.mimeData().urls()) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        """Keep accepting drag move events for local PDF files."""
        if extract_dropped_pdf(event.mimeData().urls()) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        """Emit ``pdf_file_dropped`` when a local PDF file is dropped on the canvas."""
        pdf_path = extract_dropped_pdf(event.mimeData().urls())
        if pdf_path is not None:
            event.acceptProposedAction()
            self.pdf_file_dropped.emit(pdf_path)
            return
        super().dropEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        """PDF-XChange wheel behavior: Ctrl zooms at cursor, Shift scrolls horizontally."""
        modifiers = event.modifiers()
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            delta_y = event.angleDelta().y()
            if delta_y != 0:
                self._hover_fovea_timer.stop()
                self._settle_lookahead_timer.stop()
                self._burst_settle_timer.stop()
                base = (
                    self._smooth_target_zoom
                    if self._smooth_target_zoom is not None
                    else self._zoom_factor
                )
                target = max(MIN_ZOOM, min(MAX_ZOOM, base * (1.0018**delta_y)))
                vp_pos = QPointF(event.position())
                self._last_cursor_vp_pos = vp_pos
                if (
                    self._smooth_anchor_scene is None
                    or self._smooth_anchor_vp is None
                    or math.hypot(
                        vp_pos.x() - self._smooth_anchor_vp.x(),
                        vp_pos.y() - self._smooth_anchor_vp.y(),
                    )
                    > 2.0
                ):
                    inv_t, ok = self.viewportTransform().inverted()
                    self._smooth_anchor_scene = (
                        inv_t.map(vp_pos) if ok else self.mapToScene(vp_pos.toPoint())
                    )
                self._smooth_anchor_vp = vp_pos
                self._smooth_target_zoom = target

                # Velocity-aware leapfrog overshoot during rapid zoom-in bursts
                now = time.perf_counter()
                if delta_y > 0:
                    self._pdf_renderer.cancel_speculative(RenderPriority.HOVER_FOVEA)
                    self._wheel_in_times.append(now)
                    cutoff = now - 0.220
                    while self._wheel_in_times and self._wheel_in_times[0] < cutoff:
                        self._wheel_in_times.popleft()
                    recent_in = len(self._wheel_in_times)
                    if recent_in >= 3:
                        leap_mult = 1.95
                    elif recent_in == 2:
                        leap_mult = 1.60
                    else:
                        leap_mult = 1.0
                else:
                    self._wheel_in_times.clear()
                    self._pdf_renderer.cancel_speculative(RenderPriority.CTRL_PREBAKE)
                    leap_mult = 1.0

                req_zoom = min(MAX_ZOOM, target * leap_mult)
                if (
                    delta_y > 0
                    and leap_mult > 1.0
                    and self._page_item is not None
                    and self._smooth_anchor_scene is not None
                ):
                    cov_z = self._page_item.find_covering_fovea_zoom(
                        target, self._smooth_anchor_scene
                    )
                    if cov_z is not None:
                        req_zoom = min(MAX_ZOOM, max(req_zoom, cov_z * 1.75))

                pred_rect = self._predicted_visible_rect(
                    req_zoom, self._smooth_anchor_scene, self._smooth_anchor_vp
                )
                if self._page_item is not None:
                    self._page_item.set_interactive_zooming(True)
                    if self._hires_idle_timer.isActive():
                        self._hires_idle_timer.start(300)
                    if self._page_item._renderer is not None:
                        self._pending_hd_target = (req_zoom, pred_rect)
                        self._pending_hd_burst_target = (
                            target,
                            QPointF(self._smooth_anchor_scene)
                            if self._smooth_anchor_scene is not None
                            else None,
                        )
                        self._hd_request_timer.start()
                    else:
                        self._page_item.prefetch_tiles_for_zoom(target, pred_rect)
                self._hd_refine_timer.stop()
                self._pan_hd_timer.stop()
                if not self._smooth_zoom_timer.isActive():
                    self._smooth_zoom_timer.setInterval(self._refresh_interval_ms())
                    self._smooth_last_tick = 0.0
                    self._smooth_zoom_timer.start()
                    # Immediate first step keeps response instantaneous even on single notch.
                    self._on_smooth_zoom_tick()
                event.accept()
                return
        elif modifiers & Qt.KeyboardModifier.ShiftModifier:
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta != 0:
                hsb = self.horizontalScrollBar()
                hsb.setValue(hsb.value() - delta)
                event.accept()
                return
        super().wheelEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        """Consume Qt context-menu events so they never bubble to the parent QMainWindow."""
        if (
            self._inline_text_item is not None
            and self._inline_text_item in self.items(event.pos())
        ):
            super().contextMenuEvent(event)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Handle selection, panning, calibration picking, drafting, and stamp placement."""
        if event.button() == Qt.MouseButton.MiddleButton:
            self._middle_panning = True
            self._middle_pan_last_pos = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() == Qt.MouseButton.RightButton:
            vp_pos = event.position().toPoint()
            global_pos = event.globalPosition().toPoint()

            # 1. Cancel any active drag/stroke/grab before handling idle right-click.
            if self._middle_panning or self._has_active_overlay_drag():
                self.cancel_active_interactions()
                event.accept()
                return
            if self._painting_active or self._pencil_drawing:
                self._abort_active_paint_stroke()
                self.cancel_draft()
                event.accept()
                return
            if self._shape_dragging or self._highlight_drawing:
                self.cancel_draft()
                event.accept()
                return
            if self._native_area_dragging:
                self.cancel_active_interactions()
                event.accept()
                return

            # 2. Multi-point draft in progress: valid finish creates & selects the new object;
            #    too-few-points draft cancels cleanly without getting stuck.
            if self._mode in (
                ViewerMode.POLYLINE,
                ViewerMode.AREA,
                ViewerMode.POLYLINE_SHAPE,
                ViewerMode.POLYGON_FREE,
            ) and self._draft_points:
                if self._can_finish_multipoint_draft():
                    self._finish_draft()
                else:
                    self.cancel_draft()
                event.accept()
                return

            # 3. Any other 2/3-click mode mid-draft: cancel the incomplete draft cleanly.
            if self._draft_points:
                self.cancel_draft()
                event.accept()
                return

            # 4. In SELECT mode, keep native editing context menu inside active inline text box.
            if (
                self._mode is ViewerMode.SELECT
                and self._inline_text_item is not None
                and self._inline_text_item in self.items(vp_pos)
            ):
                super().mousePressEvent(event)
                return

            # 5. Idle right-click in ANY mode: hit-test live overlays and native items,
            #    switch cleanly to SELECT, select object, sync Properties, and open options menu.
            hit_item = self._overlay_hit_at(vp_pos)
            if hit_item is not None:
                self._select_and_open_context_menu(hit_item, global_pos)
                event.accept()
                return

            # 6. Idle right-click on empty page/background.
            if self._mode is ViewerMode.SELECT:
                keys = self.selected_overlay_keys()
                if keys:
                    self.context_menu_requested.emit(global_pos, keys)
                event.accept()
                return
            if self._mode in (ViewerMode.DETECT_TEXT_AREA, ViewerMode.DETECT_OBJECTS_AREA):
                self.cancel_active_interactions()
                event.accept()
                return
            self.cancel_draft()
            event.accept()
            return

        if self._mode in (ViewerMode.SELECT, ViewerMode.PAN):
            super().mousePressEvent(event)
            return

        if self._mode in (ViewerMode.DETECT_TEXT_AREA, ViewerMode.DETECT_OBJECTS_AREA):
            if event.button() == Qt.MouseButton.LeftButton:
                pt_area = self._clamp_scene_point_to_page(
                    self.mapToScene(event.position().toPoint())
                )
                if pt_area is not None:
                    self._native_area_dragging = True
                    self._native_area_origin = pt_area
                    self._update_native_area_preview(pt_area, pt_area)
                event.accept()
                return
            super().mousePressEvent(event)
            return

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        pt = self._scene_point_clamped(self.mapToScene(event.position().toPoint()))
        if pt is None:
            return
        ctrl_held = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)

        if self._mode is ViewerMode.STAMP:
            self.stamp_place_requested.emit(pt)
            event.accept()
            return

        if self._mode is ViewerMode.TEXT:
            spec = AnnotationSpec(
                page_number=self._current_page_number,
                kind=AnnotationKind.TEXT,
                x=pt.x,
                y=pt.y,
                width=160.0,
                height=44.0,
                text="Text",
                color=self._style_color("text", "color", (0.1, 0.1, 0.12)),
                fill_color=self._style_color("text", "fill_color", (1.0, 1.0, 0.92)),
                bg_opacity=self._style_float("text", "bg_opacity", 0.85),
                font_size=self._style_float("text", "font_size", 12.0),
                opacity=self._style_float("text", "opacity", 1.0),
            )
            self.annotation_created.emit(spec)
            event.accept()
            return

        if self._mode is ViewerMode.TYPEWRITER:
            spec = AnnotationSpec(
                page_number=self._current_page_number,
                kind=AnnotationKind.TYPEWRITER,
                x=pt.x,
                y=pt.y,
                width=160.0,
                height=28.0,
                text="Text",
                color=self._style_color("text", "color", (0.1, 0.1, 0.12)),
                bg_opacity=0.0,
                font_size=self._style_float("text", "font_size", 12.0),
                opacity=self._style_float("text", "opacity", 1.0),
            )
            self.annotation_created.emit(spec)
            event.accept()
            return

        if self._mode is ViewerMode.LINE:
            if self._draft_points and ctrl_held:
                pt = snap_point_to_angle_step(self._draft_points[-1], pt, ctrl_held=True)
            self._draft_points.append(pt)
            if len(self._draft_points) >= 2:
                spec_ln = AnnotationSpec(
                    page_number=self._current_page_number,
                    kind=AnnotationKind.LINE,
                    points=(self._draft_points[0], self._draft_points[1]),
                    color=self._style_color("line", "color", (0.85, 0.12, 0.12)),
                    line_width=self._style_float("line", "line_width", 1.8),
                    line_style=self._style_line_style("line"),
                    opacity=self._style_float("line", "opacity", 1.0),
                )
                self.cancel_draft()
                self.annotation_created.emit(spec_ln)
            else:
                self._update_draft_preview()
            event.accept()
            return

        if self._is_paint_mode(self._mode) and self._paint_item is not None:
            self._painting_active = True
            self._paint_eraser_dirty = False
            self._paint_pre_stroke_strokes = list(self._paint_strokes)
            self._paint_active_samples = []
            self._paint_active_dots = []
            self._paint_active_seed = self._spray_rng.randint(1, 2_000_000_000)
            self._paint_active_start_time = time.perf_counter()
            self._paint_last_pt = pt
            self._paint_segment(pt, pt, self._mode)
            if self._mode is ViewerMode.SPRAY:
                self._spray_timer.start()
            event.accept()
            return

        if self._mode is ViewerMode.PENCIL:
            self._pencil_drawing = True
            self._draft_points = [pt]
            self._update_draft_preview(pt)
            event.accept()
            return

        if self._mode in (
            ViewerMode.RECT,
            ViewerMode.SQUARE,
            ViewerMode.ELLIPSE,
            ViewerMode.CIRCLE,
            ViewerMode.REGULAR_POLYGON,
            ViewerMode.CLOUD,
            ViewerMode.CUSTOM_SHAPE,
        ):
            self._shape_dragging = True
            self._draft_points = [pt]
            self._update_draft_preview(pt)
            event.accept()
            return

        if self._mode is ViewerMode.ANGLE:
            self._draft_points.append(pt)
            if len(self._draft_points) >= 3:
                spec_ang = MeasurementSpec(
                    page_number=self._current_page_number,
                    kind=MeasurementKind.ANGLE,
                    points=(self._draft_points[0], self._draft_points[1], self._draft_points[2]),
                    unit=self._unit,
                    calibration=self._calibration,
                )
                self.cancel_draft()
                self.measurement_created.emit(spec_ang)
            else:
                self._update_draft_preview()
            event.accept()
            return

        if self._mode is ViewerMode.CALLOUT:
            spec = AnnotationSpec(
                page_number=self._current_page_number,
                kind=AnnotationKind.CALLOUT,
                x=pt.x + 40.0,
                y=max(0.0, pt.y - 50.0),
                width=150.0,
                height=44.0,
                text="Callout",
                anchor=pt,
            )
            self.annotation_created.emit(spec)
            event.accept()
            return

        if self._mode is ViewerMode.NOTE:
            spec = AnnotationSpec(
                page_number=self._current_page_number,
                kind=AnnotationKind.NOTE,
                x=pt.x,
                y=pt.y,
                width=26.0,
                height=26.0,
                text="Comment",
            )
            self.annotation_created.emit(spec)
            event.accept()
            return

        if self._mode is ViewerMode.ARROW:
            if self._draft_points and ctrl_held:
                pt = snap_point_to_angle_step(self._draft_points[-1], pt, ctrl_held=True)
            self._draft_points.append(pt)
            if len(self._draft_points) >= 2:
                spec = AnnotationSpec(
                    page_number=self._current_page_number,
                    kind=AnnotationKind.ARROW,
                    points=(self._draft_points[0], self._draft_points[1]),
                    line_width=2.0,
                )
                self.cancel_draft()
                self.annotation_created.emit(spec)
            else:
                self._update_draft_preview()
            event.accept()
            return

        if self._mode in (ViewerMode.HIGHLIGHT, ViewerMode.UNDERLINE, ViewerMode.STRIKETHROUGH):
            self._highlight_drawing = True
            self._highlight_snap_ctrl = ctrl_held or self._mode is not ViewerMode.HIGHLIGHT
            self._draft_points = [pt]
            self._update_draft_preview(pt)
            event.accept()
            return

        if self._mode is ViewerMode.REDACT:
            self._draft_points.append(pt)
            if len(self._draft_points) >= 2:
                p0, p1 = self._draft_points[0], self._draft_points[1]
                x, y = min(p0.x, p1.x), min(p0.y, p1.y)
                w, h = max(16.0, abs(p1.x - p0.x)), max(12.0, abs(p1.y - p0.y))
                self.cancel_draft()
                self.redaction_created.emit(
                    RedactionBox(
                        page_number=self._current_page_number,
                        x=x,
                        y=y,
                        width=w,
                        height=h,
                    )
                )
            else:
                self._update_draft_preview()
            event.accept()
            return

        if self._mode is ViewerMode.CALIBRATE:
            self._draft_points.append(pt)
            if len(self._draft_points) >= 2:
                p1, p2 = self._draft_points[0], self._draft_points[1]
                self.cancel_draft()
                self.calibration_segment_picked.emit(p1, p2)
            else:
                self._update_draft_preview()
            event.accept()
            return

        if self._mode is ViewerMode.DISTANCE:
            if self._draft_points and ctrl_held:
                pt = snap_point_to_angle_step(self._draft_points[-1], pt, ctrl_held=True)
            self._draft_points.append(pt)
            if len(self._draft_points) >= 2:
                spec = MeasurementSpec(
                    page_number=self._current_page_number,
                    kind=MeasurementKind.DISTANCE,
                    points=(self._draft_points[0], self._draft_points[1]),
                    unit=self._unit,
                    calibration=self._calibration,
                )
                self.cancel_draft()
                self.measurement_created.emit(spec)
            else:
                self._update_draft_preview()
            event.accept()
            return

        if self._mode in (
            ViewerMode.POLYLINE,
            ViewerMode.AREA,
            ViewerMode.POLYLINE_SHAPE,
            ViewerMode.POLYGON_FREE,
        ):
            if self._draft_points and ctrl_held:
                pt = snap_point_to_angle_step(self._draft_points[-1], pt, ctrl_held=True)
            self._draft_points.append(pt)
            self._update_draft_preview()
            event.accept()
            return

        super().mousePressEvent(event)

    def set_flattened_overlays(self, overlays: Sequence[object]) -> None:
        """Render single-element flattened overlays as locked, non-interactive visuals."""
        for item in self._flattened_items:
            self._scene.removeItem(item)
        self._flattened_items.clear()

        for entry in overlays:
            kind = getattr(entry, "kind", "")
            spec = getattr(entry, "spec", None)
            uid = int(getattr(entry, "uid", 0))
            if spec is None:
                continue
            item: QGraphicsItem | None = None
            if kind == "measurement" and isinstance(spec, MeasurementSpec):
                item = SelectableMeasurementItem(uid=uid, spec=spec)
            elif kind == "stamp" and isinstance(spec, StampSpec):
                item = TransformableStampItem(uid=uid, spec=spec)
            elif kind == "annotation" and isinstance(spec, AnnotationSpec):
                item = TransformableAnnotationItem(uid=uid, spec=spec)
            if item is None:
                continue
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
            item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            item.setZValue(1.5)
            item.setOpacity(0.96)
            self._scene.addItem(item)
            self._flattened_items.append(item)

    def clear_native_objects(self) -> None:
        """Remove all experimental native PDF object overlays from the scene."""
        for item in self._native_items.values():
            self._scene.removeItem(item)
        self._native_items.clear()
        if self._native_region_item is not None:
            self._scene.removeItem(self._native_region_item)
            self._native_region_item = None
        self._native_objects_visible = False

    def set_native_objects(
        self,
        objects: Sequence[NativePdfObject],
        edits: dict[str, NativeObjectEdit] | None = None,
        *,
        region_rect: tuple[float, float, float, float] | None = None,
    ) -> None:
        """Display interactive dashed overlays for detected native PDF objects."""
        self.clear_native_objects()
        if region_rect is not None:
            rx0, ry0, rx1, ry1 = region_rect
            rw, rh = max(2.0, abs(rx1 - rx0)), max(2.0, abs(ry1 - ry0))
            region = QGraphicsRectItem(QRectF(min(rx0, rx1), min(ry0, ry1), rw, rh))
            rpen = QPen(QColor(8, 145, 178, 175), 1.4, Qt.PenStyle.DashDotLine)
            rpen.setCosmetic(True)
            region.setPen(rpen)
            region.setBrush(QBrush(QColor(8, 145, 178, 12)))
            region.setZValue(2.6)
            region.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._scene.addItem(region)
            self._native_region_item = region
        if not objects:
            return
        self._native_objects_visible = True
        edit_map = edits or {}
        for obj in objects:
            edit = edit_map.get(obj.obj_id)
            item = NativeObjectOverlayItem(
                obj,
                edit=edit,
                on_selected=self._on_native_item_selected,
                on_changed=self._on_native_item_changed,
                on_copy=self._on_native_item_copy,
                on_convert=self._on_native_item_convert,
            )
            self._scene.addItem(item)
            self._native_items[obj.obj_id] = item

    def _on_native_item_selected(self, obj: NativePdfObject) -> None:
        self.native_object_selected.emit(obj)

    def _on_native_item_changed(self, edit: NativeObjectEdit) -> None:
        self.native_object_changed.emit(edit)

    def _on_native_item_copy(self, obj: NativePdfObject) -> None:
        self.native_object_copy_requested.emit(obj)

    def _on_native_item_convert(self, obj: NativePdfObject) -> None:
        self.native_object_convert_requested.emit(obj)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        """Stop hover-dwell fovea timer when cursor leaves the canvas viewport."""
        self._hover_fovea_timer.stop()
        self._last_cursor_vp_pos = None
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Update live drafting rubber-band geometry under the cursor (Ctrl snaps 30°)."""
        vp_pos = QPointF(event.position())
        self._last_cursor_vp_pos = vp_pos
        cursor_scene_pt = self.mapToScene(event.position().toPoint())
        self.cursor_coords_changed.emit(float(cursor_scene_pt.x()), float(cursor_scene_pt.y()))
        self._update_brush_cursor(cursor_scene_pt)
        if self._can_prebake_fovea() and self._page_item is not None:
            if self._page_item.boundingRect().contains(cursor_scene_pt):
                moved_enough = (
                    self._last_hover_baked_vp_pos is None
                    or abs(self._zoom_factor - self._last_hover_baked_zoom)
                    > 0.01 * max(self._zoom_factor, 0.01)
                    or math.hypot(
                        vp_pos.x() - self._last_hover_baked_vp_pos.x(),
                        vp_pos.y() - self._last_hover_baked_vp_pos.y(),
                    )
                    >= 6.0
                )
                if moved_enough:
                    self._hover_fovea_timer.start()
            else:
                self._hover_fovea_timer.stop()
        else:
            self._hover_fovea_timer.stop()
        if self._native_area_dragging and self._native_area_origin is not None:
            cur = self._clamp_scene_point_to_page(cursor_scene_pt)
            if cur is not None:
                self._update_native_area_preview(self._native_area_origin, cur)
            event.accept()
            return
        if self._middle_panning and self._middle_pan_last_pos is not None:
            delta = event.position() - self._middle_pan_last_pos
            self._middle_pan_last_pos = event.position()
            hsb = self.horizontalScrollBar()
            vsb = self.verticalScrollBar()
            hsb.setValue(hsb.value() - round(delta.x()))
            vsb.setValue(vsb.value() - round(delta.y()))
            event.accept()
            return
        if self._painting_active and self._paint_last_pt is not None:
            scene_pt = self.mapToScene(event.position().toPoint())
            cur_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            self._paint_segment(self._paint_last_pt, cur_pt, self._mode)
            self._paint_last_pt = cur_pt
            event.accept()
            return
        if self._pencil_drawing and self._mode is ViewerMode.PENCIL:
            scene_pt = self.mapToScene(event.position().toPoint())
            cursor_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            if self._draft_points:
                last = self._draft_points[-1]
                if math.hypot(cursor_pt.x - last.x, cursor_pt.y - last.y) >= 2.0:
                    self._draft_points.append(cursor_pt)
            self._update_draft_preview(cursor_pt)
            event.accept()
            return
        if self._shape_dragging and self._draft_points:
            scene_pt = self.mapToScene(event.position().toPoint())
            cursor_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            self._update_draft_preview(cursor_pt)
            event.accept()
            return
        if self._highlight_drawing and self._mode in (
            ViewerMode.HIGHLIGHT,
            ViewerMode.UNDERLINE,
            ViewerMode.STRIKETHROUGH,
        ):
            scene_pt = self.mapToScene(event.position().toPoint())
            cursor_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            self._highlight_snap_ctrl = bool(
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ) or self._mode is not ViewerMode.HIGHLIGHT
            if not self._highlight_snap_ctrl and self._draft_points:
                last = self._draft_points[-1]
                if math.hypot(cursor_pt.x - last.x, cursor_pt.y - last.y) >= 2.5:
                    self._draft_points.append(cursor_pt)
            self._update_draft_preview(cursor_pt)
            event.accept()
            return
        if self._draft_points and self._mode in (
            ViewerMode.CALIBRATE,
            ViewerMode.DISTANCE,
            ViewerMode.POLYLINE,
            ViewerMode.AREA,
            ViewerMode.ANGLE,
            ViewerMode.ARROW,
            ViewerMode.LINE,
            ViewerMode.POLYLINE_SHAPE,
            ViewerMode.POLYGON_FREE,
            ViewerMode.HIGHLIGHT,
            ViewerMode.UNDERLINE,
            ViewerMode.STRIKETHROUGH,
            ViewerMode.REDACT,
        ):
            scene_pt = self.mapToScene(event.position().toPoint())
            cursor_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            ctrl_held = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if ctrl_held and self._mode in (
                ViewerMode.DISTANCE,
                ViewerMode.POLYLINE,
                ViewerMode.ARROW,
                ViewerMode.LINE,
                ViewerMode.POLYLINE_SHAPE,
                ViewerMode.POLYGON_FREE,
            ):
                cursor_pt = snap_point_to_angle_step(
                    self._draft_points[-1], cursor_pt, ctrl_held=True
                )
            self._update_draft_preview(cursor_pt)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Restore drag mode after middle-mouse panning or finalize freehand highlight."""
        if event.button() == Qt.MouseButton.LeftButton and self._native_area_dragging:
            origin = self._native_area_origin
            mode = self._mode
            end_pt = self._clamp_scene_point_to_page(
                self.mapToScene(event.position().toPoint())
            )
            self._clear_native_area_preview()
            self.hide_hud()
            if origin is not None and end_pt is not None:
                x0, y0 = min(origin.x, end_pt.x), min(origin.y, end_pt.y)
                x1, y1 = max(origin.x, end_pt.x), max(origin.y, end_pt.y)
                if (x1 - x0) >= 4.0 and (y1 - y0) >= 4.0:
                    self.native_area_selected.emit(mode, (x0, y0, x1, y1))
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._painting_active:
            self._spray_timer.stop()
            finished = self._current_active_stroke()
            changed = False
            if self._mode is ViewerMode.ERASER:
                changed = self._paint_eraser_dirty
            elif finished is not None:
                self._paint_strokes.append(
                    PaintStroke(
                        uid=self._alloc_paint_uid(),
                        tool=finished.tool,
                        color=finished.color,
                        width_pt=finished.width_pt,
                        opacity=finished.opacity,
                        samples=finished.samples,
                        dots=finished.dots,
                        seed=finished.seed,
                    )
                )
                changed = True
            self._painting_active = False
            self._paint_eraser_dirty = False
            self._paint_last_pt = None
            self._paint_active_samples = []
            self._paint_active_dots = []
            self._paint_pre_stroke_strokes = None
            if self._paint_item is not None:
                self._paint_item.set_strokes(self._paint_strokes, active=None)
            if changed:
                png = self.export_paint_layer_png()
                self.paint_strokes_changed.emit(tuple(self._paint_strokes), png)
                self.paint_layer_changed.emit(png)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._pencil_drawing:
            scene_pt = self.mapToScene(event.position().toPoint())
            end_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            pts = list(self._draft_points)
            self.cancel_draft()
            if pts:
                if len(pts) == 1:
                    pts.append(Point2D(end_pt.x + 1.0, end_pt.y))
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.PENCIL,
                        points=tuple(pts),
                        color=self._style_color("pencil", "color", (0.85, 0.12, 0.12)),
                        line_width=self._style_float("pencil", "line_width", 2.5),
                        opacity=self._style_float("pencil", "opacity", 1.0),
                    )
                )
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._shape_dragging:
            scene_pt = self.mapToScene(event.position().toPoint())
            end_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            mode = self._mode
            p0 = self._draft_points[0] if self._draft_points else end_pt
            self.cancel_draft()
            dx, dy = end_pt.x - p0.x, end_pt.y - p0.y
            shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if mode in (ViewerMode.SQUARE, ViewerMode.CIRCLE) or shift_held:
                side = max(abs(dx), abs(dy))
                dx = side if dx >= 0 else -side
                dy = side if dy >= 0 else -side
            x0, y0 = min(p0.x, p0.x + dx), min(p0.y, p0.y + dy)
            w, h = max(16.0, abs(dx)), max(16.0, abs(dy))
            sc = self._style_color("shape", "color", (0.12, 0.35, 0.85))
            fc = self._style_color("shape", "fill_color", (0.25, 0.55, 0.95))
            bg_op = self._style_float("shape", "bg_opacity", 0.12)
            lw = self._style_float("shape", "line_width", 1.8)
            ls = self._style_line_style("shape")
            op = self._style_float("shape", "opacity", 1.0)
            if mode in (ViewerMode.RECT, ViewerMode.SQUARE):
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.RECT,
                        x=x0, y=y0, width=w, height=h,
                        color=sc, fill_color=fc, bg_opacity=bg_op,
                        line_width=lw, line_style=ls, opacity=op,
                    )
                )
            elif mode in (ViewerMode.ELLIPSE, ViewerMode.CIRCLE):
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.ELLIPSE,
                        x=x0, y=y0, width=w, height=h,
                        color=sc, fill_color=fc, bg_opacity=bg_op,
                        line_width=lw, line_style=ls, opacity=op,
                    )
                )
            elif mode is ViewerMode.REGULAR_POLYGON:
                pts_rp = regular_polygon_points(
                    x0 + w * 0.5, y0 + h * 0.5, w * 0.5, h * 0.5, self._polygon_sides
                )
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.POLYGON,
                        x=x0, y=y0, width=w, height=h,
                        points=pts_rp, sides=self._polygon_sides,
                        color=sc, fill_color=fc, bg_opacity=bg_op,
                        line_width=lw, line_style=ls, opacity=op,
                    )
                )
            elif mode is ViewerMode.CLOUD:
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.CLOUD,
                        x=x0, y=y0, width=w, height=h,
                        color=(0.85, 0.12, 0.12), fill_color=fc, bg_opacity=0.0,
                        line_width=lw, line_style=ls, opacity=op,
                    )
                )
            elif mode is ViewerMode.CUSTOM_SHAPE and self._active_custom_shape is not None:
                cs = self._active_custom_shape
                pts_cs = instantiate_custom_shape_points(cs.norm_points, x0, y0, w, h)
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.POLYGON if cs.closed else AnnotationKind.POLYLINE,
                        x=x0, y=y0, width=w, height=h,
                        points=pts_cs, custom_shape_name=cs.name,
                        color=sc, fill_color=fc, bg_opacity=bg_op,
                        line_width=lw, line_style=ls, opacity=op,
                    )
                )
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._highlight_drawing
            and self._mode in (
                ViewerMode.HIGHLIGHT,
                ViewerMode.UNDERLINE,
                ViewerMode.STRIKETHROUGH,
            )
        ):
            scene_pt = self.mapToScene(event.position().toPoint())
            end_pt = Point2D(float(scene_pt.x()), float(scene_pt.y()))
            pts = list(self._draft_points)
            cur_mode = self._mode
            use_snap = self._highlight_snap_ctrl or bool(
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
            )
            self.cancel_draft()
            if pts:
                p0 = pts[0]
                if cur_mode in (ViewerMode.UNDERLINE, ViewerMode.STRIKETHROUGH):
                    m_kind = (
                        AnnotationKind.UNDERLINE
                        if cur_mode is ViewerMode.UNDERLINE
                        else AnnotationKind.STRIKETHROUGH
                    )
                    mc = self._style_color("markup", "color", (0.9, 0.12, 0.12))
                    mlw = self._style_float("markup", "line_width", 1.8)
                    mop = self._style_float("markup", "opacity", 0.95)
                    if self._page_item is not None:
                        rects = snap_highlight_rects_to_page_text(
                            self._page_item._page, p0, end_pt
                        )
                        if rects:
                            for rx, ry, rw, rh in rects:
                                self.annotation_created.emit(
                                    AnnotationSpec(
                                        page_number=self._current_page_number,
                                        kind=m_kind,
                                        x=rx, y=ry, width=rw, height=rh,
                                        color=mc, line_width=mlw, opacity=mop,
                                    )
                                )
                            event.accept()
                            return
                    # Fallback on scans without embedded text: clean horizontal line segment
                    self.annotation_created.emit(
                        AnnotationSpec(
                            page_number=self._current_page_number,
                            kind=m_kind,
                            points=(p0, Point2D(end_pt.x, p0.y)),
                            color=mc, line_width=mlw, opacity=mop,
                        )
                    )
                    event.accept()
                    return
                if use_snap and self._page_item is not None:
                    rects = snap_highlight_rects_to_page_text(self._page_item._page, p0, end_pt)
                    if rects:
                        for rx, ry, rw, rh in rects:
                            self.annotation_created.emit(
                                AnnotationSpec(
                                    page_number=self._current_page_number,
                                    kind=AnnotationKind.HIGHLIGHT,
                                    x=rx,
                                    y=ry,
                                    width=rw,
                                    height=rh,
                                    fill_color=self._highlight_color,
                                    opacity=self._highlight_opacity,
                                )
                            )
                        event.accept()
                        return
                if len(pts) == 1:
                    pts.append(Point2D(end_pt.x + 1.0, end_pt.y))
                elif math.hypot(end_pt.x - pts[-1].x, end_pt.y - pts[-1].y) >= 1.0:
                    pts.append(end_pt)
                self.annotation_created.emit(
                    AnnotationSpec(
                        page_number=self._current_page_number,
                        kind=AnnotationKind.HIGHLIGHT,
                        points=tuple(pts),
                        line_width=self._highlight_width,
                        fill_color=self._highlight_color,
                        opacity=self._highlight_opacity,
                    )
                )
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton and self._middle_panning:
            self._middle_panning = False
            self._middle_pan_last_pos = None
            self._apply_mode_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Finish an active polyline/area draft on double click; pass through otherwise."""
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._mode in (
                ViewerMode.POLYLINE,
                ViewerMode.AREA,
                ViewerMode.POLYLINE_SHAPE,
                ViewerMode.POLYGON_FREE,
            )
            and self._draft_points
        ):
            if self._can_finish_multipoint_draft():
                self._finish_draft()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Support drafting keys, clipboard paste, grouping, locking, and delete."""
        if event.key() == Qt.Key.Key_Control and not event.isAutoRepeat():
            self._schedule_ctrl_fovea_prebake()
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_C:
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self.copy_style_requested.emit()
                else:
                    self.copy_requested.emit()
                event.accept()
                return
            if event.key() == Qt.Key.Key_D:
                self.duplicate_requested.emit()
                event.accept()
                return
            if event.key() == Qt.Key.Key_V:
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self.paste_style_requested.emit()
                else:
                    self.paste_requested.emit()
                event.accept()
                return
            if event.key() == Qt.Key.Key_G:
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self.ungroup_requested.emit()
                else:
                    self.group_requested.emit()
                event.accept()
                return
            if event.key() == Qt.Key.Key_L:
                self.lock_toggle_requested.emit()
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_active_interactions()
            event.accept()
            return
        if mods == Qt.KeyboardModifier.NoModifier:
            mode_shortcuts = {
                Qt.Key.Key_V: ViewerMode.SELECT,
                Qt.Key.Key_H: ViewerMode.PAN,
                Qt.Key.Key_D: ViewerMode.DISTANCE,
                Qt.Key.Key_P: ViewerMode.POLYLINE,
                Qt.Key.Key_A: ViewerMode.AREA,
                Qt.Key.Key_S: ViewerMode.STAMP,
                Qt.Key.Key_T: ViewerMode.TEXT,
                Qt.Key.Key_M: ViewerMode.HIGHLIGHT,
                Qt.Key.Key_R: ViewerMode.REDACT,
                Qt.Key.Key_L: ViewerMode.LINE,
                Qt.Key.Key_O: ViewerMode.PENCIL,
                Qt.Key.Key_U: ViewerMode.RECT,
            }
            target_mode = mode_shortcuts.get(event.key())
            if target_mode is not None:
                self.mode_shortcut_requested.emit(target_mode)
                event.accept()
                return
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._mode in (
                ViewerMode.POLYLINE,
                ViewerMode.AREA,
                ViewerMode.POLYLINE_SHAPE,
                ViewerMode.POLYGON_FREE,
            )
            and self._draft_points
        ):
            if self._can_finish_multipoint_draft():
                self._finish_draft()
            else:
                self.cancel_draft()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._scene.selectedItems():
            self.delete_selected_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class NativeObjectOverlayItem(QGraphicsRectItem):
    """Lightweight read-only overlay for detecting & copying native PDF objects."""

    def __init__(
        self,
        obj: NativePdfObject,
        *,
        edit: NativeObjectEdit | None = None,
        on_selected: object = None,
        on_changed: object = None,
        on_copy: object = None,
        on_convert: object = None,
    ) -> None:
        r = edit.new_rect if edit is not None else obj.rect
        raw_w = r[2] - r[0]
        raw_h = r[3] - r[1]
        bx = r[0] - (4.0 - raw_w * 0.5) if raw_w < 8.0 else r[0]
        by = r[1] - (4.0 - raw_h * 0.5) if raw_h < 8.0 else r[1]
        bw = max(8.0, raw_w)
        bh = max(8.0, raw_h)
        super().__init__(QRectF(bx, by, bw, bh))
        self.native_obj = obj
        self.native_edit = edit
        self._on_selected = on_selected
        self._on_changed = on_changed
        self._on_copy = on_copy
        self._on_convert = on_convert
        self._drag_start_rect = self.rect()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setAcceptHoverEvents(True)
        self.setZValue(3.0)
        self._update_style()

    def _update_style(self) -> None:
        if self.native_obj.kind is NativeObjectKind.TEXT:
            accent = QColor(8, 145, 178)  # teal
        elif self.native_obj.kind is NativeObjectKind.ANNOTATION:
            accent = QColor(217, 119, 6)  # amber
        elif self.native_obj.kind is NativeObjectKind.IMAGE:
            accent = QColor(124, 58, 237)  # violet
        else:
            accent = QColor(5, 150, 105)  # emerald

        if self.native_edit is not None and self.native_edit.deleted:
            accent = QColor(220, 38, 38)
            self.setBrush(QBrush(QColor(220, 38, 38, 55)))
        elif self.isSelected():
            self.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), 42)))
        else:
            self.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), 18)))

        pen = QPen(accent, 1.8 if self.isSelected() else 1.2, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        self.setPen(pen)

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        self._update_style()
        super().paint(painter, option, widget)
        if self.native_obj.kind is NativeObjectKind.VECTOR and len(self.native_obj.points) >= 2:
            vpen = QPen(QColor(5, 150, 105), 2.0 if self.isSelected() else 1.4)
            vpen.setCosmetic(True)
            painter.setPen(vpen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pts = [QPointF(px, py) for px, py in self.native_obj.points]
            if self.native_obj.shape_kind == "polygon" and len(pts) >= 3:
                painter.drawPolygon(QPolygonF(pts))
            else:
                path = QPainterPath(pts[0])
                for pt in pts[1:]:
                    path.lineTo(pt)
                painter.drawPath(path)
        if self.native_edit is None:
            return
        r = self.rect()
        if self.native_edit.deleted:
            painter.setPen(QPen(QColor(220, 38, 38), 1.6))
            painter.drawLine(r.topLeft(), r.bottomRight())
            painter.drawLine(r.topRight(), r.bottomLeft())
        elif (
            self.native_obj.kind is NativeObjectKind.TEXT
            and self.native_edit.new_text is not None
        ):
            painter.fillRect(r, QColor(255, 255, 255, 240))
            rc, gc, bc = self.native_edit.color
            painter.setPen(QColor.fromRgbF(rc, gc, bc))
            font = QFont("Segoe UI", max(6, round(self.native_edit.font_size)))
            painter.setFont(font)
            painter.drawText(
                r,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                self.native_edit.new_text,
            )

    def mousePressEvent(self, event: object) -> None:  # noqa: N802
        super().mousePressEvent(event)  # type: ignore[arg-type]
        if callable(self._on_selected):
            self._on_selected(self.native_obj)

    def mouseDoubleClickEvent(self, event: object) -> None:  # noqa: N802
        super().mouseDoubleClickEvent(event)  # type: ignore[arg-type]
        if callable(self._on_convert):
            self._on_convert(self.native_obj)
        elif callable(self._on_copy):
            self._on_copy(self.native_obj)
