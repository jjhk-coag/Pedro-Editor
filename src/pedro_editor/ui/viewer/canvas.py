"""Interactive tiled graphics canvas for A1/A0 PDF viewing, measuring, and stamping."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from enum import StrEnum

import pymupdf
from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsItemGroup,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QWidget,
)

from pedro_editor.core.measure import (
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
    evaluate_measurement,
)
from pedro_editor.core.stamps import StampSpec, render_stamp_image
from pedro_editor.ui.viewer.tile_cache import PdfTileCache

MIN_ZOOM = 0.1
MAX_ZOOM = 8.0
ZOOM_STEP = 1.25
STAMP_PREVIEW_DPI = 144


class ViewerMode(StrEnum):
    """Active interaction mode of :class:`PdfCanvasView`."""

    PAN = "pan"
    CALIBRATE = "calibrate"
    DISTANCE = "distance"
    POLYLINE = "polyline"
    AREA = "area"
    STAMP = "stamp"


def quantize_zoom(zoom: float) -> float:
    """Quantize zoom factor to coarse steps to avoid tile-cache thrashing during micro-zoom."""
    clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
    stepped = round(clamped * 20.0) / 20.0
    return max(MIN_ZOOM, min(MAX_ZOOM, stepped))


def pil_rgba_to_qimage(img: Image.Image) -> QImage:
    """Convert a Pillow image into an owned RGBA ``QImage`` safely."""
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(
        data,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QImage.Format.Format_RGBA8888,
    )
    return qimg.copy()


class TiledPageItem(QGraphicsItem):
    """Graphics item rendering only the visible tiles of a PDF page via :class:`PdfTileCache`."""

    def __init__(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        cache: PdfTileCache,
    ) -> None:
        super().__init__()
        self._page = page
        self._doc_key = doc_key
        self._page_index = page_index
        self._cache = cache
        self._page_rect = pymupdf.Rect(page.rect)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption, True)
        self.setZValue(0.0)

    @property
    def page_rect(self) -> pymupdf.Rect:
        """PDF page bounds in point coordinates."""
        return self._page_rect

    def boundingRect(self) -> QRectF:  # noqa: N802
        """Return page bounding rectangle in PDF point coordinates."""
        return QRectF(0.0, 0.0, float(self._page_rect.width), float(self._page_rect.height))

    def paint(  # noqa: N802
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        """Render only tiles intersecting ``option.exposedRect`` at the quantized view zoom."""
        _ = widget
        bounds = self.boundingRect()
        painter.fillRect(bounds, QColor(255, 255, 255))

        exposed = option.exposedRect.intersected(bounds)
        if exposed.isEmpty():
            return

        transform = painter.worldTransform()
        raw_zoom = math.hypot(transform.m11(), transform.m12())
        qzoom = quantize_zoom(raw_zoom if raw_zoom > 1e-6 else 1.0)
        zoom_milli = max(1, round(qzoom * 1000.0))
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
                tile_img = self._cache.get_tile(
                    self._page,
                    self._doc_key,
                    self._page_index,
                    actual_zoom,
                    col,
                    row,
                )
                if tile_img is None or tile_img.isNull():
                    continue
                target = QRectF(
                    col * tile_pt,
                    row * tile_pt,
                    tile_img.width() / actual_zoom,
                    tile_img.height() / actual_zoom,
                )
                painter.drawImage(target, tile_img)

        border_pen = QPen(QColor(150, 160, 175))
        border_pen.setCosmetic(True)
        border_pen.setWidthF(1.0)
        painter.setPen(border_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(bounds)


class StampOverlayItem(QGraphicsPixmapItem):
    """Movable, selectable stamp overlay backed by :func:`render_stamp_image`."""

    def __init__(
        self,
        spec: StampSpec,
        overlay_index: int,
        *,
        on_moved: Callable[[int, StampSpec], None] | None = None,
        dpi: int = STAMP_PREVIEW_DPI,
    ) -> None:
        super().__init__()
        self._spec = spec
        self._overlay_index = overlay_index
        self._on_moved = on_moved
        self._dpi = dpi
        self._scale_factor = 72.0 / float(dpi)

        rendered = render_stamp_image(spec, dpi=dpi)
        qimg = pil_rgba_to_qimage(rendered)
        pixmap = QPixmap.fromImage(qimg)
        self.setPixmap(pixmap)
        self.setScale(self._scale_factor)

        self._rendered_w_pt = rendered.width * self._scale_factor
        self._rendered_h_pt = rendered.height * self._scale_factor
        self._offset_x = (self._rendered_w_pt - spec.placement.width) / 2.0
        self._offset_y = (self._rendered_h_pt - spec.placement.height) / 2.0

        self._suppress_callback = True
        self.setPos(
            spec.placement.x - self._offset_x,
            spec.placement.y - self._offset_y,
        )
        self._suppress_callback = False

        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setZValue(20.0)
        self.setData(0, ("stamp", overlay_index))

    @property
    def spec(self) -> StampSpec:
        """Current stamp specification reflecting any interactive repositioning."""
        return self._spec

    @property
    def overlay_index(self) -> int:
        """Index of this stamp in the owning viewer tab's stamp list."""
        return self._overlay_index

    def itemChange(  # noqa: N802
        self,
        change: QGraphicsItem.GraphicsItemChange,
        value: object,
    ) -> object:
        """Sync stamp placement coordinates whenever the item is dragged."""
        if (
            change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged
            and not self._suppress_callback
        ):
            pos = self.pos()
            new_x = pos.x() + self._offset_x
            new_y = pos.y() + self._offset_y
            new_placement = replace(self._spec.placement, x=new_x, y=new_y)
            self._spec = replace(self._spec, placement=new_placement)
            if self._on_moved is not None:
                self._on_moved(self._overlay_index, self._spec)
        return super().itemChange(change, value)


def _measurement_anchor(spec: MeasurementSpec) -> QPointF:
    if spec.kind is MeasurementKind.DISTANCE:
        p1, p2 = spec.points
        return QPointF(0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y))
    if spec.kind is MeasurementKind.POLYLINE:
        p_mid = spec.points[len(spec.points) // 2]
        return QPointF(p_mid.x, p_mid.y)
    cx = sum(p.x for p in spec.points) / len(spec.points)
    cy = sum(p.y for p in spec.points) / len(spec.points)
    return QPointF(cx, cy)


def _build_measurement_overlay_item(
    spec: MeasurementSpec,
    overlay_index: int,
) -> QGraphicsItemGroup:
    group = QGraphicsItemGroup()
    group.setZValue(15.0)
    group.setData(0, ("measurement", overlay_index))

    r, g, b = (round(c * 255) for c in spec.color)
    stroke_color = QColor(r, g, b)
    pen = QPen(stroke_color, spec.line_width)
    pen.setCosmetic(True)

    if spec.kind is MeasurementKind.DISTANCE:
        p1, p2 = spec.points
        line = QGraphicsLineItem(p1.x, p1.y, p2.x, p2.y)
        line.setPen(pen)
        group.addToGroup(line)
    elif spec.kind is MeasurementKind.POLYLINE:
        path = QPainterPath(QPointF(spec.points[0].x, spec.points[0].y))
        for pt in spec.points[1:]:
            path.lineTo(pt.x, pt.y)
        path_item = QGraphicsPathItem(path)
        path_item.setPen(pen)
        group.addToGroup(path_item)
    else:
        poly = QPolygonF([QPointF(p.x, p.y) for p in spec.points])
        poly_item = QGraphicsPolygonItem(poly)
        poly_item.setPen(pen)
        fill = QColor(r, g, b, 56)
        poly_item.setBrush(QBrush(fill))
        group.addToGroup(poly_item)

    # Vertex markers
    marker_brush = QBrush(stroke_color)
    marker_pen = QPen(QColor(255, 255, 255), 1.0)
    marker_pen.setCosmetic(True)
    for pt in spec.points:
        dot = QGraphicsEllipseItem(pt.x - 3.0, pt.y - 3.0, 6.0, 6.0)
        dot.setBrush(marker_brush)
        dot.setPen(marker_pen)
        dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, False)
        group.addToGroup(dot)

    # Label callout
    value = evaluate_measurement(spec)
    text = spec.label_override if spec.label_override is not None else value.formatted
    anchor = _measurement_anchor(spec)

    text_item = QGraphicsSimpleTextItem(text)
    font = QFont()
    font.setPointSize(9)
    font.setBold(True)
    text_item.setFont(font)
    text_item.setBrush(QBrush(stroke_color))

    tb = text_item.boundingRect()
    pad_x, pad_y = 5.0, 2.5
    bg_rect = QRectF(
        anchor.x() - tb.width() * 0.5 - pad_x,
        anchor.y() - tb.height() - 6.0 - pad_y,
        tb.width() + pad_x * 2.0,
        tb.height() + pad_y * 2.0,
    )
    bg_item = QGraphicsRectItem(bg_rect)
    bg_item.setBrush(QBrush(QColor(255, 255, 240, 230)))
    bg_pen = QPen(stroke_color, 1.0)
    bg_pen.setCosmetic(True)
    bg_item.setPen(bg_pen)
    text_item.setPos(bg_rect.left() + pad_x, bg_rect.top() + pad_y)

    group.addToGroup(bg_item)
    group.addToGroup(text_item)
    return group


class PdfCanvasView(QGraphicsView):
    """Tiled PDF canvas supporting smooth pan/zoom, drafting measurements, and placing stamps."""

    zoom_changed = Signal(float)
    calibration_segment_picked = Signal(object, object)
    measurement_created = Signal(object)
    stamp_place_requested = Signal(object)
    stamp_moved = Signal(int, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setBackgroundBrush(QColor(225, 229, 235))
        self.setScene(self._scene)

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._page_item: TiledPageItem | None = None
        self._current_page_number: int = 1
        self._mode: ViewerMode = ViewerMode.PAN
        self._calibration: ScaleCalibration = ScaleCalibration.from_ratio(1.0)
        self._unit: MeasureUnit = MeasureUnit.M
        self._zoom_factor: float = 1.0

        self._measurement_items: dict[int, QGraphicsItem] = {}
        self._stamp_items: dict[int, StampOverlayItem] = {}

        self._draft_points: list[Point2D] = []
        self._draft_preview_items: list[QGraphicsItem] = []
        self._middle_panning = False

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

    def set_page(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        cache: PdfTileCache,
    ) -> None:
        """Display ``page`` using tiled rendering backed by ``cache``."""
        self.cancel_draft()
        self.clear_overlays()
        if self._page_item is not None:
            self._scene.removeItem(self._page_item)
            self._page_item = None

        self._current_page_number = page_index + 1
        self._page_item = TiledPageItem(page, doc_key, page_index, cache)
        self._scene.addItem(self._page_item)
        rect = self._page_item.boundingRect()
        margin = 24.0
        self._scene.setSceneRect(rect.adjusted(-margin, -margin, margin, margin))
        self.viewport().update()

    def clear_page(self) -> None:
        """Remove current page and all overlays from the scene."""
        self.cancel_draft()
        self.clear_overlays()
        if self._page_item is not None:
            self._scene.removeItem(self._page_item)
            self._page_item = None
        self._scene.setSceneRect(QRectF())
        self.viewport().update()

    def set_mode(self, mode: ViewerMode) -> None:
        """Switch active tool mode and update cursor/drag behavior."""
        if mode != self._mode:
            self.cancel_draft()
        self._mode = mode
        if mode is ViewerMode.PAN:
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def set_calibration(self, calibration: ScaleCalibration) -> None:
        """Update active scale calibration used for newly created measurements."""
        self._calibration = calibration

    def set_unit(self, unit: MeasureUnit) -> None:
        """Update active display unit used for newly created measurements."""
        self._unit = unit

    # ------------------------------------------------------------------
    # Zoom & fit controls
    # ------------------------------------------------------------------

    def set_zoom(self, factor: float) -> None:
        """Set absolute view zoom factor clamped to ``[MIN_ZOOM, MAX_ZOOM]``."""
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(factor)))
        self._zoom_factor = clamped
        self.resetTransform()
        self.scale(clamped, clamped)
        self.zoom_changed.emit(clamped)
        self.viewport().update()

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
        self.centerOn(self._page_item.boundingRect().center())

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
        self.centerOn(rect.center())

    # ------------------------------------------------------------------
    # Overlays management
    # ------------------------------------------------------------------

    def add_measurement_overlay(self, spec: MeasurementSpec, index: int) -> None:
        """Add a visual measurement overlay item to the scene."""
        self.remove_overlay("measurement", index)
        item = _build_measurement_overlay_item(spec, index)
        self._measurement_items[index] = item
        self._scene.addItem(item)

    def add_stamp_overlay(self, spec: StampSpec, index: int) -> None:
        """Add a movable stamp overlay item to the scene."""
        self.remove_overlay("stamp", index)
        item = StampOverlayItem(
            spec,
            index,
            on_moved=lambda idx, updated: self.stamp_moved.emit(idx, updated),
        )
        self._stamp_items[index] = item
        self._scene.addItem(item)

    def remove_overlay(self, kind: str, index: int) -> None:
        """Remove a single overlay item by ``kind`` (``'measurement'``/``'stamp'``) and index."""
        target = self._measurement_items if kind == "measurement" else self._stamp_items
        item = target.pop(index, None)
        if item is not None:
            self._scene.removeItem(item)

    def clear_overlays(self) -> None:
        """Remove all measurement and stamp overlays from the scene."""
        for item in self._measurement_items.values():
            self._scene.removeItem(item)
        self._measurement_items.clear()
        for item in self._stamp_items.values():
            self._scene.removeItem(item)
        self._stamp_items.clear()

    # ------------------------------------------------------------------
    # Drafting helpers
    # ------------------------------------------------------------------

    def cancel_draft(self) -> None:
        """Discard any in-progress calibration or measurement draft."""
        self._draft_points.clear()
        self._clear_draft_preview()

    def _clear_draft_preview(self) -> None:
        for item in self._draft_preview_items:
            self._scene.removeItem(item)
        self._draft_preview_items.clear()

    def _update_draft_preview(self, cursor_pt: Point2D | None = None) -> None:
        self._clear_draft_preview()
        if not self._draft_points:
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

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        """Zoom view anchored under the mouse cursor."""
        delta = event.angleDelta().y()
        if delta > 0:
            self.zoom_in()
            event.accept()
        elif delta < 0:
            self.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Handle panning, calibration picking, measurement drafting, and stamp placement."""
        if event.button() == Qt.MouseButton.MiddleButton:
            self._middle_panning = True
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            fake_event = QMouseEvent(
                event.type(),
                event.position(),
                event.globalPosition(),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                event.modifiers(),
            )
            super().mousePressEvent(fake_event)
            return

        if self._mode is ViewerMode.PAN:
            super().mousePressEvent(event)
            return

        if event.button() == Qt.MouseButton.RightButton:
            if self._mode in (ViewerMode.POLYLINE, ViewerMode.AREA) and self._draft_points:
                self._finish_draft()
                event.accept()
                return
            self.cancel_draft()
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        pt = self._scene_point_clamped(self.mapToScene(event.position().toPoint()))
        if pt is None:
            return

        if self._mode is ViewerMode.STAMP:
            self.stamp_place_requested.emit(pt)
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

        if self._mode in (ViewerMode.POLYLINE, ViewerMode.AREA):
            self._draft_points.append(pt)
            self._update_draft_preview()
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Update live drafting rubber-band geometry under the cursor."""
        if self._draft_points and self._mode in (
            ViewerMode.CALIBRATE,
            ViewerMode.DISTANCE,
            ViewerMode.POLYLINE,
            ViewerMode.AREA,
        ):
            scene_pt = self.mapToScene(event.position().toPoint())
            self._update_draft_preview(Point2D(float(scene_pt.x()), float(scene_pt.y())))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Restore drag mode after middle-mouse panning."""
        if event.button() == Qt.MouseButton.MiddleButton and self._middle_panning:
            self._middle_panning = False
            fake_event = QMouseEvent(
                event.type(),
                event.position(),
                event.globalPosition(),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                event.modifiers(),
            )
            super().mouseReleaseEvent(fake_event)
            if self._mode is not ViewerMode.PAN:
                self.setDragMode(QGraphicsView.DragMode.NoDrag)
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Finish an active polyline or polygon area measurement on double click."""
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._mode in (ViewerMode.POLYLINE, ViewerMode.AREA)
            and self._draft_points
        ):
            self._finish_draft()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Support Enter to finish and Escape to cancel in-progress drafts."""
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_draft()
            event.accept()
            return
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._mode in (ViewerMode.POLYLINE, ViewerMode.AREA)
            and self._draft_points
        ):
            self._finish_draft()
            event.accept()
            return
        super().keyPressEvent(event)
