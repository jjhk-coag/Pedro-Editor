"""Interactive tiled graphics canvas for A1/A0 PDF viewing, measuring, and stamping."""

from __future__ import annotations

import math
from enum import StrEnum
from pathlib import Path

import pymupdf
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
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
)
from pedro_editor.core.stamps import StampSpec
from pedro_editor.ui.viewer.tile_cache import PdfTileCache
from pedro_editor.ui.viewer.transform_handles import (
    SelectableMeasurementItem,
    TransformableStampItem,
)

MIN_ZOOM = 0.1
MAX_ZOOM = 8.0
ZOOM_STEP = 1.25


class ViewerMode(StrEnum):
    """Active interaction mode of :class:`PdfCanvasView`."""

    SELECT = "select"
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


class PdfCanvasView(QGraphicsView):
    """Tiled PDF canvas supporting smooth anchored zoom, selection handles, and drafting."""

    zoom_changed = Signal(float)
    calibration_segment_picked = Signal(object, object)
    measurement_created = Signal(object)
    stamp_place_requested = Signal(object)
    stamp_changed = Signal(int, object)
    measurement_changed = Signal(int, object)
    element_edit_requested = Signal(str, int)
    element_selected = Signal(str, int)
    selection_cleared = Signal()
    delete_selected_requested = Signal()
    pdf_file_dropped = Signal(Path)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._scene.setBackgroundBrush(QColor(225, 229, 235))
        self.setScene(self._scene)

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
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

        self._draft_points: list[Point2D] = []
        self._draft_preview_items: list[QGraphicsItem] = []
        self._middle_panning = False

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

    def _apply_mode_cursor(self) -> None:
        if self._mode is ViewerMode.PAN:
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._mode is ViewerMode.SELECT:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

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
        self._apply_mode_cursor()

    def set_calibration(self, calibration: ScaleCalibration) -> None:
        """Update active scale calibration used for newly created measurements."""
        self._calibration = calibration

    def set_unit(self, unit: MeasureUnit) -> None:
        """Update active display unit used for newly created measurements."""
        self._unit = unit

    # ------------------------------------------------------------------
    # Zoom & fit controls (anchored, no jump)
    # ------------------------------------------------------------------

    def zoom_at(self, factor: float, viewport_pos: QPointF | None = None) -> None:
        """Zoom to ``factor`` keeping the scene point under ``viewport_pos`` pinned."""
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(factor)))
        if viewport_pos is not None:
            anchor_pt = viewport_pos.toPoint()
        else:
            anchor_pt = self.viewport().rect().center()

        scene_anchor = self.mapToScene(anchor_pt)
        prev_anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        try:
            self._zoom_factor = clamped
            self.setTransform(QTransform.fromScale(clamped, clamped))
            new_vp_pos = self.mapFromScene(scene_anchor)
            dx = new_vp_pos.x() - anchor_pt.x()
            dy = new_vp_pos.y() - anchor_pt.y()
            hsb = self.horizontalScrollBar()
            vsb = self.verticalScrollBar()
            hsb.setValue(hsb.value() + dx)
            vsb.setValue(vsb.value() + dy)
        finally:
            self.setTransformationAnchor(prev_anchor)

        self.zoom_changed.emit(clamped)
        for stamp_item in self._stamp_items.values():
            stamp_item.set_view_zoom(clamped)
        for meas_item in self._measurement_items.values():
            meas_item.set_view_zoom(clamped)
        self.viewport().update()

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
    # Overlays management (bound by stable UID)
    # ------------------------------------------------------------------

    def add_measurement_overlay(self, uid: int, spec: MeasurementSpec) -> None:
        """Add a selectable measurement overlay item bound to ``uid``."""
        self.remove_overlay("measurement", uid)
        item = SelectableMeasurementItem(uid, spec)
        item.set_view_zoom(self._zoom_factor)
        item.spec_changed.connect(self.measurement_changed.emit)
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

    def add_stamp_overlay(self, uid: int, spec: StampSpec) -> None:
        """Add a transformable stamp overlay item bound to ``uid``."""
        self.remove_overlay("stamp", uid)
        item = TransformableStampItem(uid, spec)
        item.set_view_zoom(self._zoom_factor)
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

    def remove_overlay(self, kind: str, uid: int) -> None:
        """Remove a single overlay item by ``kind`` (``'measurement'``/``'stamp'``) and ``uid``."""
        if kind == "measurement":
            item: QGraphicsItem | None = self._measurement_items.pop(uid, None)
        else:
            item = self._stamp_items.pop(uid, None)
        if item is not None:
            self._scene.removeItem(item)

    def clear_overlays(self) -> None:
        """Remove all measurement and stamp overlays from the scene."""
        for meas_item in self._measurement_items.values():
            self._scene.removeItem(meas_item)
        self._measurement_items.clear()
        for stamp_item in self._stamp_items.values():
            self._scene.removeItem(stamp_item)
        self._stamp_items.clear()

    def select_overlay(self, kind: str, uid: int) -> None:
        """Select a single overlay item programmatically by ``kind`` and ``uid``."""
        self._scene.clearSelection()
        if kind == "measurement":
            item: QGraphicsItem | None = self._measurement_items.get(uid)
        else:
            item = self._stamp_items.get(uid)
        if item is not None:
            item.setSelected(True)

    def _on_scene_selection_changed(self) -> None:
        selected = self._scene.selectedItems()
        for item in selected:
            data = item.data(0)
            if isinstance(data, tuple) and len(data) == 2:
                kind, uid = data
                if isinstance(kind, str) and isinstance(uid, int):
                    self.element_selected.emit(kind, uid)
                    return
        self.selection_cleared.emit()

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
                new_zoom = self._zoom_factor * (1.0015**delta_y)
                self.zoom_at(new_zoom, event.position())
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

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Handle selection, panning, calibration picking, drafting, and stamp placement."""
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

        if self._mode in (ViewerMode.SELECT, ViewerMode.PAN):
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
            self._apply_mode_cursor()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Finish an active polyline/area draft on double click; pass through otherwise."""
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
        """Support Enter to finish, Escape to cancel drafts, and Delete for selected overlays."""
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
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._scene.selectedItems():
            self.delete_selected_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)
