"""UI tests for M15 area-based native PDF text/object detection & editable conversion."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from pedro_editor.core import AnnotationKind, NativeObjectKind, StampKind
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.viewer import ViewerMode


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _create_rich_native_pdf(path: Path) -> Path:
    """Create a synthetic PDF with distinct top-left and bottom-right native objects."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        # Region A (top-left: x in [40..300], y in [40..440])
        page.insert_text(
            (60, 85),
            "Plan instalacji A1",
            fontsize=14,
            color=(0.1, 0.2, 0.5),
        )
        page.draw_line((60, 140), (230, 140), color=(0.85, 0.12, 0.12), width=2.4)
        page.draw_polyline(
            [(60, 185), (140, 215), (230, 180)],
            color=(0.05, 0.55, 0.25),
            width=1.8,
        )
        page.draw_rect(
            pymupdf.Rect(60, 245, 195, 305),
            color=(0.1, 0.3, 0.8),
            fill=(0.86, 0.92, 1.0),
            width=2.0,
        )
        page.draw_polyline(
            [(60, 345), (170, 345), (115, 415)],
            closePath=True,
            color=(0.55, 0.12, 0.65),
            fill=(0.95, 0.88, 1.0),
            width=1.6,
        )
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 32, 32), 0)
        pix.set_rect(pix.irect, (235, 120, 30))
        page.insert_image(pymupdf.Rect(210, 245, 280, 315), stream=pix.tobytes("png"))
        annot = page.add_text_annot((225, 355), "Uwaga konstrukcyjna")
        annot.update()

        # Region B (bottom-right: outside Region A)
        page.insert_text((360, 680), "Poza zaznaczeniem B2", fontsize=13)
        page.draw_rect(pymupdf.Rect(360, 710, 520, 780), color=(0.2, 0.2, 0.2), width=2.0)
        annot_far = page.add_text_annot((430, 620), "Odlegla adnotacja")
        annot_far.update()
        doc.save(path)
    return path


def _drag_canvas_scene_rect(
    canvas,
    p0_scene: tuple[float, float],
    p1_scene: tuple[float, float],
    *,
    release: bool = True,
) -> None:
    """Simulate a real mouse press -> move -> optional release drag on PdfCanvasView."""
    vp0 = canvas.mapFromScene(QPointF(p0_scene[0], p0_scene[1]))
    vp1 = canvas.mapFromScene(QPointF(p1_scene[0], p1_scene[1]))
    press = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(vp0),
        QPointF(vp0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mousePressEvent(press)
    move = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(vp1),
        QPointF(vp1),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    canvas.mouseMoveEvent(move)
    if release:
        rel = QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPointF(vp1),
            QPointF(vp1),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.mouseReleaseEvent(rel)


def test_native_buttons_enter_area_mode_with_crosshair_hint_and_escape_cancel(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = _create_rich_native_pdf(tmp_path / "area_ux.pdf")
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        win.resize(1280, 820)
        win.show()
        qapp.processEvents()

        # Clicking Wykryj tekst enters DETECT_TEXT_AREA without dumping whole-page overlays
        tab._native_text_btn.setChecked(True)
        qapp.processEvents()
        assert tab._canvas.mode is ViewerMode.DETECT_TEXT_AREA
        assert tab._canvas.viewport().cursor().shape() == Qt.CursorShape.CrossCursor
        assert tab._native_hint_lbl.isVisible()
        assert tab._native_hint_lbl.text() == tr("native_area_text_hint", "pl")
        assert len(tab._detected_native_objs) == 0
        assert len(tab._canvas._native_items) == 0

        # Switching to Wykryj obiekty enters DETECT_OBJECTS_AREA cleanly
        tab._native_objects_btn.setChecked(True)
        qapp.processEvents()
        assert tab._canvas.mode is ViewerMode.DETECT_OBJECTS_AREA
        assert not tab._native_text_btn.isChecked()
        assert tab._native_hint_lbl.text() == tr("native_area_objects_hint", "pl")
        assert len(tab._canvas._native_items) == 0

        # Dragging shows dashed rubberband preview while dragging
        _drag_canvas_scene_rect(tab._canvas, (40.0, 40.0), (295.0, 430.0), release=False)
        assert tab._canvas._native_area_dragging is True
        assert tab._canvas._native_area_preview_item is not None

        # Pressing Escape cancels drag + area mode cleanly and returns to SELECT
        esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        tab._canvas.keyPressEvent(esc)
        qapp.processEvents()
        assert tab._canvas.mode is ViewerMode.SELECT
        assert tab._canvas._native_area_dragging is False
        assert tab._canvas._native_area_preview_item is None
        assert not tab._native_objects_btn.isChecked()
        assert not tab._native_hint_lbl.isVisible()
        assert len(tab._canvas._native_items) == 0
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_drag_text_area_detects_region_only_and_converts_to_editable_text_with_undo(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = _create_rich_native_pdf(tmp_path / "area_text.pdf")
    win = MainWindow(lang="en")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        win.resize(1280, 820)
        win.show()
        qapp.processEvents()

        tab._native_text_btn.setChecked(True)
        assert tab._native_hint_lbl.text() == tr("native_area_text_hint", "en")

        _drag_canvas_scene_rect(tab._canvas, (40.0, 45.0), (280.0, 125.0), release=True)
        qapp.processEvents()

        # Only top-left text is detected; bottom-right text is excluded
        assert len(tab._detected_native_objs) == 1
        det = tab._detected_native_objs[0]
        assert det.kind is NativeObjectKind.TEXT
        assert "Plan instalacji A1" in det.text
        assert tab._native_edit_group.isVisible()

        # Clipboard copy still works
        assert tab.copy_native_object_to_clipboard(det) is True
        assert "Plan instalacji A1" in (QApplication.clipboard().text() or "")

        # Convert via Properties button -> real editable TEXT annotation, auto-selected, SELECT mode
        tab._native_convert_all_btn.click()
        qapp.processEvents()

        anns = tab.session.all_annotations()
        assert len(anns) == 1
        ann_spec = anns[0].spec
        assert ann_spec.kind is AnnotationKind.TEXT
        assert "Plan instalacji A1" in ann_spec.text
        assert ann_spec.bg_opacity == pytest.approx(0.0, abs=1e-6)
        assert ann_spec.x == pytest.approx(det.rect[0], abs=0.5)
        assert ann_spec.y == pytest.approx(det.rect[1], abs=0.5)
        assert tab._canvas.mode is ViewerMode.SELECT
        assert ("annotation", anns[0].uid) in tab._canvas.selected_overlay_keys()
        assert len(tab._canvas._native_items) == 0

        # Full Undo / Redo
        tab.undo_stack.undo()
        assert len(tab.session.all_annotations()) == 0
        tab.undo_stack.redo()
        assert len(tab.session.all_annotations()) == 1
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_drag_objects_area_converts_vectors_image_and_annotation_in_single_undo(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = _create_rich_native_pdf(tmp_path / "area_objects.pdf")
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        win.resize(1280, 820)
        win.show()
        qapp.processEvents()

        tab._native_objects_btn.setChecked(True)
        _drag_canvas_scene_rect(tab._canvas, (40.0, 120.0), (295.0, 435.0), release=True)
        qapp.processEvents()

        kinds = {o.kind for o in tab._detected_native_objs}
        assert NativeObjectKind.VECTOR in kinds
        assert NativeObjectKind.IMAGE in kinds
        assert NativeObjectKind.ANNOTATION in kinds
        assert NativeObjectKind.TEXT not in kinds
        # Bottom-right rect/annot outside drag rect are NOT detected
        assert all(o.rect[0] < 320.0 for o in tab._detected_native_objs)

        # Convert all detected objects in a single undoable step
        created = tab.convert_native_objects_to_editable()
        qapp.processEvents()
        assert len(created) == len(tab._detected_native_objs) or len(created) >= 6

        anns = tab.session.all_annotations()
        stamps = tab.session.all_stamps()
        ann_kinds = {a.spec.kind for a in anns}
        assert AnnotationKind.LINE in ann_kinds
        assert AnnotationKind.POLYLINE in ann_kinds
        assert AnnotationKind.RECT in ann_kinds
        assert AnnotationKind.POLYGON in ann_kinds
        assert AnnotationKind.TEXT in ann_kinds  # from native annotation with content

        assert len(stamps) == 1
        assert stamps[0].spec.kind is StampKind.IMAGE
        assert stamps[0].spec.image_path is not None
        assert stamps[0].spec.image_path.is_file()
        assert stamps[0].spec.image_path.suffix.lower() == ".png"

        # Auto-selected in SELECT mode so user can drag/resize/rotate immediately
        assert tab._canvas.mode is ViewerMode.SELECT
        selected = set(tab._canvas.selected_overlay_keys())
        assert set(created).issubset(selected)

        # Single Undo removes every converted editable object at once; Redo restores them
        tab.undo_stack.undo()
        assert len(tab.session.all_annotations()) == 0
        assert len(tab.session.all_stamps()) == 0
        tab.undo_stack.redo()
        assert len(tab.session.all_annotations()) == len(anns)
        assert len(tab.session.all_stamps()) == 1
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_double_click_detected_native_item_converts_it_to_editable_object(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = _create_rich_native_pdf(tmp_path / "area_dblclick.pdf")
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        win.resize(1280, 820)
        win.show()
        qapp.processEvents()

        tab._native_text_btn.setChecked(True)
        tab.detect_native_in_area((40.0, 45.0, 280.0, 125.0))
        assert len(tab._canvas._native_items) == 1
        item = next(iter(tab._canvas._native_items.values()))
        # Simulate double-click callback on detected item
        tab._canvas._on_native_item_convert(item.native_obj)
        qapp.processEvents()

        anns = tab.session.all_annotations()
        assert len(anns) == 1
        assert anns[0].spec.kind is AnnotationKind.TEXT
        assert tab._canvas.mode is ViewerMode.SELECT
        assert ("annotation", anns[0].uid) in tab._canvas.selected_overlay_keys()
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_empty_area_clear_button_and_single_selected_convert(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = _create_rich_native_pdf(tmp_path / "area_edge.pdf")
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        win.resize(1280, 820)
        win.show()
        qapp.processEvents()

        # Empty area drag produces 0 items and keeps inspector hidden
        tab._native_objects_btn.setChecked(True)
        _drag_canvas_scene_rect(tab._canvas, (350.0, 50.0), (520.0, 180.0), release=True)
        qapp.processEvents()
        assert len(tab._detected_native_objs) == 0
        assert not tab._native_edit_group.isVisible()

        # Detect objects in Region A, then clear via "Wyczyść wykryte" button
        tab._native_objects_btn.setChecked(True)
        _drag_canvas_scene_rect(tab._canvas, (40.0, 120.0), (295.0, 435.0), release=True)
        qapp.processEvents()
        assert len(tab._detected_native_objs) >= 5
        assert tab._native_edit_group.isVisible()

        tab._native_restore_btn.click()
        qapp.processEvents()
        assert len(tab._detected_native_objs) == 0
        assert len(tab._canvas._native_items) == 0
        assert not tab._native_edit_group.isVisible()

        # Re-detect and convert only the selected single item via Properties button
        tab._native_objects_btn.setChecked(True)
        _drag_canvas_scene_rect(tab._canvas, (40.0, 235.0), (205.0, 315.0), release=True)
        qapp.processEvents()
        assert len(tab._detected_native_objs) >= 1
        tab._native_delete_btn.click()
        qapp.processEvents()
        assert len(tab.session.all_annotations()) + len(tab.session.all_stamps()) == 1
        assert tab._canvas.mode is ViewerMode.SELECT
    finally:
        win._viewer_tab.close_all_documents()
        win.close()

