"""Regression tests for v0.3.0-m16: right-click select & manipulate from creation modes."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu

import pedro_editor.ui.viewer.viewer_tab as viewer_tab_mod
from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    RedactionBox,
    ScaleCalibration,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.viewer.canvas import PdfCanvasView, ViewerMode
from pedro_editor.ui.viewer.transform_handles import (
    HandleRole,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableStampItem,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _vp_point(canvas: PdfCanvasView, scene_x: float, scene_y: float) -> QPoint:
    return canvas.mapFromScene(QPointF(scene_x, scene_y))


def _mouse_press(
    canvas: PdfCanvasView,
    vp_pos: QPoint,
    button: Qt.MouseButton,
    *,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QMouseEvent:
    global_pos = QPointF(canvas.viewport().mapToGlobal(vp_pos))
    ev = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(vp_pos),
        global_pos,
        button,
        button,
        modifiers,
    )
    canvas.mousePressEvent(ev)
    return ev


def _mouse_move(
    canvas: PdfCanvasView,
    vp_pos: QPoint,
    buttons: Qt.MouseButton = Qt.MouseButton.NoButton,
    *,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QMouseEvent:
    global_pos = QPointF(canvas.viewport().mapToGlobal(vp_pos))
    ev = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(vp_pos),
        global_pos,
        Qt.MouseButton.NoButton,
        buttons,
        modifiers,
    )
    canvas.mouseMoveEvent(ev)
    return ev


def _mouse_release(
    canvas: PdfCanvasView,
    vp_pos: QPoint,
    button: Qt.MouseButton,
    *,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QMouseEvent:
    global_pos = QPointF(canvas.viewport().mapToGlobal(vp_pos))
    ev = QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease,
        QPointF(vp_pos),
        global_pos,
        button,
        Qt.MouseButton.NoButton,
        modifiers,
    )
    canvas.mouseReleaseEvent(ev)
    return ev


def _right_click_scene(canvas: PdfCanvasView, scene_x: float, scene_y: float) -> QMouseEvent:
    vp = _vp_point(canvas, scene_x, scene_y)
    ev = _mouse_press(canvas, vp, Qt.MouseButton.RightButton)
    _mouse_release(canvas, vp, Qt.MouseButton.RightButton)
    return ev


def _lpm_drag_scene(
    canvas: PdfCanvasView,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    release: bool = True,
) -> None:
    vp0 = _vp_point(canvas, start[0], start[1])
    vp1 = _vp_point(canvas, end[0], end[1])
    _mouse_press(canvas, vp0, Qt.MouseButton.LeftButton)
    _mouse_move(canvas, vp1, Qt.MouseButton.LeftButton)
    if release:
        _mouse_release(canvas, vp1, Qt.MouseButton.LeftButton)


def _install_nonblocking_menu(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[QMenu, object]]:
    """Patch viewer_tab.QMenu with a subclass whose exec() records & closes immediately."""
    opened: list[tuple[QMenu, object]] = []

    class _NonBlockingMenu(QMenu):
        def exec(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
            _ = kwargs
            opened.append((self, args[0] if args else None))
            return None

    monkeypatch.setattr(viewer_tab_mod, "QMenu", _NonBlockingMenu)
    return opened


def _create_sample_pdf(path: Path) -> Path:
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text((80, 90), "Native Sample Text", fontsize=14)
        page.draw_rect(pymupdf.Rect(70, 70, 260, 110), color=(0.2, 0.3, 0.6), width=1.2)
        doc.save(path)
    return path


def test_paint_layer_and_chrome_never_swallow_overlay_hit_tests(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """_PaintLayerItem (Z=12), brush cursor (Z=950), and flattened items never block hit-tests."""
    pdf = _create_sample_pdf(tmp_path / "hit_layers.pdf")
    win = MainWindow(lang="pl")
    try:
        win.resize(1200, 800)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()
        canvas = tab._canvas

        assert canvas._paint_item is not None
        assert canvas._paint_item.shape().isEmpty() is True

        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80.0, 200.0), Point2D(260.0, 200.0)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(1.0),
            )
        )
        s_uid = tab.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(
                    page_number=1, x=80.0, y=260.0, width=160.0, height=60.0
                ),
            )
        )
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=80.0,
                y=360.0,
                width=140.0,
                height=70.0,
            )
        )
        r_uid = tab.add_redaction(
            RedactionBox(page_number=1, x=300.0, y=360.0, width=120.0, height=50.0)
        )

        # Draw paint strokes right over all overlays and hover brush cursor over them.
        tab.set_mode(ViewerMode.BRUSH)
        canvas._paint_segment(Point2D(60.0, 200.0), Point2D(440.0, 420.0), ViewerMode.BRUSH)
        for sx, sy, expected in (
            (170.0, 200.0, ("measurement", m_uid)),
            (160.0, 290.0, ("stamp", s_uid)),
            (150.0, 395.0, ("annotation", a_uid)),
            (360.0, 385.0, ("redaction", r_uid)),
        ):
            canvas._update_brush_cursor(QPointF(sx, sy))
            hit = canvas._overlay_hit_at(_vp_point(canvas, sx, sy))
            assert hit is not None
            assert hit.data(0) == expected

        # Flattened overlay must never be hit or selectable via right-click.
        canvas.select_overlay("annotation", a_uid)
        tab.flatten_selected_element()
        qapp.processEvents()
        assert canvas._overlay_hit_at(_vp_point(canvas, 150.0, 395.0)) is None
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_right_click_object_in_all_38_modes_switches_selects_syncs_and_opens_menu(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idle right-click on an object in EVERY ViewerMode switches to SELECT first & opens menu."""
    pdf = create_multipage_pdf(tmp_path / "all_modes.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        win.resize(1280, 820)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()
        canvas = tab._canvas

        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=140.0,
                y=160.0,
                width=140.0,
                height=80.0,
            )
        )
        rect_item = canvas._annotation_items[a_uid]

        menu_opens: list[list[tuple[str, int]]] = []
        opened_menus = _install_nonblocking_menu(monkeypatch)

        def _capture_menu(_pos: object, keys: object) -> None:
            if isinstance(keys, list):
                menu_opens.append(list(keys))

        canvas.context_menu_requested.connect(_capture_menu)

        # Verify signal ordering: mode MUST already be SELECT when element_selected fires.
        modes_at_select: list[ViewerMode] = []
        canvas.element_selected.connect(lambda _k, _u: modes_at_select.append(canvas.mode))

        all_modes = list(ViewerMode)
        assert len(all_modes) == 38

        for mode in all_modes:
            canvas._scene.clearSelection()
            tab._editing_target = None
            tab.set_mode(mode)
            if canvas._is_paint_mode(mode):
                canvas._update_brush_cursor(QPointF(210.0, 200.0))
            menu_opens.clear()
            modes_at_select.clear()

            # Right-click empty page in non-SELECT mode must NOT open context menu.
            if mode is not ViewerMode.SELECT:
                assert tab._select_btn.isChecked() is False, f"SELECT stayed checked in {mode}"
                _right_click_scene(canvas, 500.0, 680.0)
                assert menu_opens == [], f"Unexpected menu on empty page in {mode}"
                tab.set_mode(mode)
                if canvas._is_paint_mode(mode):
                    canvas._update_brush_cursor(QPointF(210.0, 200.0))

            # Right-click directly on the existing rectangle overlay.
            _right_click_scene(canvas, 210.0, 200.0)

            assert canvas.mode is ViewerMode.SELECT, f"Mode did not switch from {mode}"
            assert tab._select_btn.isChecked() is True
            assert all(b.isChecked() for b in tab._synced_mode_buttons[ViewerMode.SELECT])
            assert all(not b.isChecked() for b in tab._synced_mode_buttons[ViewerMode.PAN])
            assert tab._native_text_btn.isChecked() is False
            assert tab._native_objects_btn.isChecked() is False
            assert canvas.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
            assert canvas.dragMode() == PdfCanvasView.DragMode.RubberBandDrag
            if canvas._brush_cursor_item is not None:
                assert canvas._brush_cursor_item.isVisible() is False

            assert rect_item.isSelected() is True, f"Overlay not selected from {mode}"
            assert tab._editing_target == ("annotation", a_uid), (
                f"Properties not synced from {mode}"
            )
            assert modes_at_select and all(m is ViewerMode.SELECT for m in modes_at_select)
            assert menu_opens == [[("annotation", a_uid)]], f"Menu not opened from {mode}"
            assert len(opened_menus) >= 1
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_post_ppm_immediate_lpm_move_resize_rotate_vertex_escape_and_undo_redo(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After PPM in creation mode, LPM immediately moves, resizes, rotates, vertex-drags + Undo."""
    pdf = create_multipage_pdf(tmp_path / "manipulate.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        win.resize(1280, 820)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()
        canvas = tab._canvas

        _install_nonblocking_menu(monkeypatch)

        rect_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=100.0,
                y=120.0,
                width=120.0,
                height=80.0,
            )
        )
        stamp_uid = tab.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(
                    page_number=1, x=300.0, y=120.0, width=140.0, height=60.0
                ),
            )
        )
        line_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(100.0, 320.0), Point2D(260.0, 320.0)),
                line_width=1.5,
            )
        )
        meas_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(100.0, 400.0), Point2D(260.0, 400.0)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(1.0),
            )
        )
        red_uid = tab.add_redaction(
            RedactionBox(page_number=1, x=300.0, y=320.0, width=120.0, height=60.0)
        )
        qapp.processEvents()

        # 1) Start in RECT mode -> PPM on rect -> immediate LPM body move + Undo/Redo
        tab.set_mode(ViewerMode.RECT)
        _right_click_scene(canvas, 160.0, 160.0)
        assert canvas.mode is ViewerMode.SELECT
        assert canvas._annotation_items[rect_uid].isSelected() is True

        _lpm_drag_scene(canvas, (160.0, 160.0), (210.0, 195.0))
        moved = tab.session.get_annotation(rect_uid)
        assert moved is not None
        assert moved.spec.x == pytest.approx(150.0, abs=2.0)
        assert moved.spec.y == pytest.approx(155.0, abs=2.0)

        tab.undo_stack.undo()
        assert tab.session.get_annotation(rect_uid).spec.x == pytest.approx(100.0, abs=1.0)
        tab.undo_stack.redo()
        assert tab.session.get_annotation(rect_uid).spec.x == pytest.approx(150.0, abs=2.0)

        # 2) Start in BRUSH mode -> PPM on rect -> immediate LPM SE handle resize
        tab.set_mode(ViewerMode.BRUSH)
        _right_click_scene(canvas, 200.0, 195.0)
        se = canvas._annotation_items[rect_uid]._resize_handles()["se"]
        _lpm_drag_scene(canvas, (se.x(), se.y()), (se.x() + 45.0, se.y() + 25.0))
        resized = tab.session.get_annotation(rect_uid).spec
        assert resized.width == pytest.approx(165.0, abs=3.0)
        assert resized.height == pytest.approx(105.0, abs=3.0)

        # 3) Start in STAMP mode -> PPM on stamp -> immediate LPM rotate handle drag
        tab.set_mode(ViewerMode.STAMP)
        _right_click_scene(canvas, 370.0, 150.0)
        st_item = canvas._stamp_items[stamp_uid]
        assert st_item.isSelected() is True
        rot_scene = st_item.mapToScene(st_item._handle_center(HandleRole.ROTATE))
        _lpm_drag_scene(
            canvas,
            (rot_scene.x(), rot_scene.y()),
            (rot_scene.x() + 55.0, rot_scene.y() + 20.0),
        )
        rotated = tab.session.get_stamp(stamp_uid).spec
        assert abs(rotated.placement.rotation) > 15.0

        # 4) Start in LINE mode -> PPM on thin line (5 px off center) -> immediate LPM vertex drag
        tab.set_mode(ViewerMode.LINE)
        _right_click_scene(canvas, 180.0, 325.0)
        assert canvas._annotation_items[line_uid].isSelected() is True
        _lpm_drag_scene(canvas, (260.0, 320.0), (310.0, 355.0))
        l_spec = tab.session.get_annotation(line_uid).spec
        assert l_spec.points[1].x == pytest.approx(310.0, abs=3.0)
        assert l_spec.points[1].y == pytest.approx(355.0, abs=3.0)

        # 5) Start in DISTANCE mode -> PPM on measurement -> immediate LPM vertex drag
        tab.set_mode(ViewerMode.DISTANCE)
        _right_click_scene(canvas, 180.0, 405.0)
        assert canvas._measurement_items[meas_uid].isSelected() is True
        _lpm_drag_scene(canvas, (260.0, 400.0), (290.0, 430.0))
        m_spec = tab.session.get_measurement(meas_uid).spec
        assert m_spec.points[1].x == pytest.approx(290.0, abs=3.0)

        # 6) Start in REDACT mode -> PPM on redaction -> LPM drag cancelled with Escape
        tab.set_mode(ViewerMode.REDACT)
        _right_click_scene(canvas, 360.0, 350.0)
        assert canvas._redaction_items[red_uid].isSelected() is True
        undo_before = tab.undo_stack.count()
        _lpm_drag_scene(canvas, (360.0, 350.0), (430.0, 410.0), release=False)
        esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        canvas.keyPressEvent(esc)
        assert tab.session.get_redaction(red_uid).spec.x == pytest.approx(300.0, abs=1.0)
        assert tab.undo_stack.count() == undo_before
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_multipoint_valid_finish_vs_incomplete_and_mid_drag_mid_stroke_rmb(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid multi-point RMB finishes & selects new item; incomplete/mid-drag/mid-stroke cancel."""
    pdf = create_multipage_pdf(tmp_path / "drafts.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        win.resize(1280, 820)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()
        canvas = tab._canvas

        menu_calls: list[object] = []
        _install_nonblocking_menu(monkeypatch)
        canvas.context_menu_requested.connect(lambda _p, keys: menu_calls.append(keys))

        # Big background rectangle underneath where we will draw multi-point shapes.
        bg_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=40.0,
                y=40.0,
                width=420.0,
                height=420.0,
            )
        )

        # 1) Valid POLYLINE finish via PPM over existing bg rect -> creates & selects measurement
        tab.set_mode(ViewerMode.POLYLINE)
        _mouse_press(canvas, _vp_point(canvas, 80.0, 80.0), Qt.MouseButton.LeftButton)
        _mouse_press(canvas, _vp_point(canvas, 180.0, 80.0), Qt.MouseButton.LeftButton)
        _right_click_scene(canvas, 180.0, 80.0)
        assert canvas.mode is ViewerMode.SELECT
        assert len(tab.measurements) == 1
        poly_uid = next(iter(canvas._measurement_items))
        assert canvas._measurement_items[poly_uid].isSelected() is True
        assert canvas._annotation_items[bg_uid].isSelected() is False
        assert menu_calls == []

        # 2) Valid AREA finish via PPM -> creates & selects area measurement with handles
        tab.set_mode(ViewerMode.AREA)
        for pt in ((90.0, 140.0), (190.0, 140.0), (190.0, 220.0)):
            _mouse_press(canvas, _vp_point(canvas, pt[0], pt[1]), Qt.MouseButton.LeftButton)
        _right_click_scene(canvas, 150.0, 180.0)
        assert canvas.mode is ViewerMode.SELECT
        assert len(tab.measurements) == 2
        selected_keys = canvas.selected_overlay_keys()
        assert len(selected_keys) == 1 and selected_keys[0][0] == "measurement"
        assert menu_calls == []

        # 3) Valid POLYLINE_SHAPE & POLYGON_FREE finish via PPM -> creates & selects annotation
        tab.set_mode(ViewerMode.POLYLINE_SHAPE)
        _mouse_press(canvas, _vp_point(canvas, 90.0, 260.0), Qt.MouseButton.LeftButton)
        _mouse_press(canvas, _vp_point(canvas, 210.0, 260.0), Qt.MouseButton.LeftButton)
        _right_click_scene(canvas, 210.0, 260.0)
        assert canvas.mode is ViewerMode.SELECT
        assert canvas.selected_overlay_keys()[0][0] == "annotation"
        assert canvas.selected_overlay_keys()[0][1] != bg_uid

        tab.set_mode(ViewerMode.POLYGON_FREE)
        for pt in ((240.0, 120.0), (320.0, 120.0), (280.0, 200.0)):
            _mouse_press(canvas, _vp_point(canvas, pt[0], pt[1]), Qt.MouseButton.LeftButton)
        _right_click_scene(canvas, 280.0, 160.0)
        assert canvas.mode is ViewerMode.SELECT
        assert canvas.selected_overlay_keys()[0][0] == "annotation"
        assert menu_calls == []

        # 4) Incomplete AREA draft (only 2 points) + PPM -> cancels cleanly, not stuck, no menu
        before_meas = len(tab.measurements)
        tab.set_mode(ViewerMode.AREA)
        _mouse_press(canvas, _vp_point(canvas, 100.0, 300.0), Qt.MouseButton.LeftButton)
        _mouse_press(canvas, _vp_point(canvas, 200.0, 300.0), Qt.MouseButton.LeftButton)
        _right_click_scene(canvas, 150.0, 300.0)
        assert canvas._draft_points == []
        assert len(tab.measurements) == before_meas
        assert menu_calls == []

        # 5) 2-click LINE mid-draft (1 point) + PPM -> cancels draft, no menu
        tab.set_mode(ViewerMode.LINE)
        _mouse_press(canvas, _vp_point(canvas, 110.0, 340.0), Qt.MouseButton.LeftButton)
        _right_click_scene(canvas, 150.0, 340.0)
        assert canvas._draft_points == []
        assert menu_calls == []

        # 6) Drag-create RECT mid-drag + PPM -> cancels drag cleanly, no menu
        tab.set_mode(ViewerMode.RECT)
        _lpm_drag_scene(canvas, (100.0, 100.0), (200.0, 180.0), release=False)
        assert canvas._shape_dragging is True
        _right_click_scene(canvas, 200.0, 180.0)
        assert canvas._shape_dragging is False
        assert canvas._draft_points == []
        assert menu_calls == []

        # 7) SPRAY mid-stroke + PPM -> aborts stroke, stops _spray_timer, restores strokes
        tab.set_mode(ViewerMode.SPRAY)
        _lpm_drag_scene(canvas, (120.0, 120.0), (160.0, 140.0), release=False)
        assert canvas._painting_active is True
        assert canvas._spray_timer.isActive() is True
        _right_click_scene(canvas, 160.0, 140.0)
        assert canvas._painting_active is False
        assert canvas._spray_timer.isActive() is False
        assert len(canvas.get_paint_strokes()) == 0
        assert menu_calls == []

        # 8) SELECT mode mid-LPM-drag + PPM -> cancels drag, restores position, no menu
        tab.set_mode(ViewerMode.SELECT)
        canvas.select_overlay("annotation", bg_uid)
        _lpm_drag_scene(canvas, (200.0, 200.0), (260.0, 250.0), release=False)
        _right_click_scene(canvas, 260.0, 250.0)
        assert canvas._annotation_items[bg_uid].spec.x == pytest.approx(40.0, abs=1.0)
        assert menu_calls == []
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_multiselection_group_lock_native_edit_element_and_no_qmainwindow_bubble(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-selection, groups, locked items, native items, edit_element, and contextMenuEvent."""
    pdf = _create_sample_pdf(tmp_path / "edge_cases.pdf")
    win = MainWindow(lang="pl")
    try:
        win.resize(1280, 820)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()
        canvas = tab._canvas

        _install_nonblocking_menu(monkeypatch)
        menu_keys_log: list[list[tuple[str, int]]] = []
        canvas.context_menu_requested.connect(lambda _p, k: menu_keys_log.append(list(k)))

        a1 = tab.add_annotation(
            AnnotationSpec(
                page_number=1, kind=AnnotationKind.RECT, x=80.0, y=160.0, width=100.0, height=60.0
            )
        )
        a2 = tab.add_annotation(
            AnnotationSpec(
                page_number=1, kind=AnnotationKind.RECT, x=220.0, y=160.0, width=100.0, height=60.0
            )
        )

        # 1) Multi-selection preserved when PPM hits already-selected item in creation mode
        canvas.select_overlays([("annotation", a1), ("annotation", a2)])
        tab.set_mode(ViewerMode.RECT)
        menu_keys_log.clear()
        _right_click_scene(canvas, 270.0, 190.0)
        assert canvas.mode is ViewerMode.SELECT
        assert set(canvas.selected_overlay_keys()) == {("annotation", a1), ("annotation", a2)}
        assert menu_keys_log[-1][0] == ("annotation", a2)
        assert tab._editing_target == ("annotation", a2)
        multi_menu = tab._build_context_menu(menu_keys_log[-1])
        multi_enabled = {a.text(): a.isEnabled() for a in multi_menu.actions() if a.text()}
        assert multi_enabled[tab._t("viewer_group_btn")] is True

        # 2) Group sync on PPM from creation mode + immediate LPM group move in 1 Undo step
        tab.group_selected()
        canvas._scene.clearSelection()
        tab.set_mode(ViewerMode.ARROW)
        _right_click_scene(canvas, 130.0, 190.0)
        assert canvas.mode is ViewerMode.SELECT
        assert set(canvas.selected_overlay_keys()) == {("annotation", a1), ("annotation", a2)}
        grp_menu = tab._build_context_menu(canvas.selected_overlay_keys())
        grp_enabled = {a.text(): a.isEnabled() for a in grp_menu.actions() if a.text()}
        assert grp_enabled[tab._t("viewer_ungroup_btn")] is True
        a2_x_before = tab.session.get_annotation(a2).spec.x
        _lpm_drag_scene(canvas, (130.0, 190.0), (170.0, 210.0))
        assert tab.session.get_annotation(a2).spec.x == pytest.approx(a2_x_before + 40.0, abs=2.0)
        tab.undo_stack.undo()
        assert tab.session.get_annotation(a2).spec.x == pytest.approx(a2_x_before, abs=1.0)
        # edit_element on the second grouped member must target a2 (not overwrite with a1)
        tab.set_mode(ViewerMode.STAMP)
        tab.edit_element("annotation", a2)
        assert canvas.mode is ViewerMode.SELECT
        assert tab._editing_target == ("annotation", a2)
        tab.ungroup_selected()

        # 3) Locked item: PPM selects & opens menu with Unlock enabled; Unlock allows LPM drag
        canvas.select_overlay("annotation", a1)
        tab.toggle_lock_selected()
        assert tab.session.is_locked("annotation", a1) is True
        canvas._scene.clearSelection()
        tab.set_mode(ViewerMode.PEN)
        _right_click_scene(canvas, 130.0, 190.0)
        assert canvas.mode is ViewerMode.SELECT
        assert canvas._annotation_items[a1].isSelected() is True
        menu = tab._build_context_menu([("annotation", a1)])
        del_act = menu.actions()[-1]
        assert del_act.isEnabled() is False
        tab.toggle_lock_selected()
        assert tab.session.is_locked("annotation", a1) is False
        _lpm_drag_scene(canvas, (130.0, 190.0), (160.0, 190.0))
        assert tab.session.get_annotation(a1).spec.x == pytest.approx(110.0, abs=2.0)

        # 4) NativeObjectOverlayItem hit by PPM in PEN mode (bypasses _PaintLayerItem Z=12)
        detected = tab.detect_native_in_area(
            (60.0, 60.0, 280.0, 120.0), mode=ViewerMode.DETECT_TEXT_AREA
        )
        assert len(detected) >= 1
        nat_obj = detected[0]
        nat_menu_calls: list[object] = []
        canvas.native_object_context_menu_requested.connect(
            lambda _p, obj: nat_menu_calls.append(obj)
        )
        tab.set_mode(ViewerMode.PEN)
        nx = 0.5 * (nat_obj.rect[0] + nat_obj.rect[2])
        ny = 0.5 * (nat_obj.rect[1] + nat_obj.rect[3])
        canvas._update_brush_cursor(QPointF(nx, ny))
        _right_click_scene(canvas, nx, ny)
        assert canvas.mode is ViewerMode.SELECT
        assert len(nat_menu_calls) == 1
        assert nat_menu_calls[0].obj_id == nat_obj.obj_id

        # 5) edit_element() & Objects List click switch to SELECT from any mode
        tab.set_mode(ViewerMode.STAMP)
        tab.edit_element("annotation", a2)
        assert canvas.mode is ViewerMode.SELECT
        assert canvas._annotation_items[a2].isSelected() is True
        assert tab._editing_target == ("annotation", a2)
        assert tab._stamp_group.isHidden() is True

        tab.set_mode(ViewerMode.RECT)
        tab.set_objects_visible(True)
        assert tab._objects_list.count() >= 1
        tab._on_objects_list_clicked(tab._objects_list.item(0))
        assert canvas.mode is ViewerMode.SELECT

        # 6) QContextMenuEvent is accepted by canvas and never bubbles to QMainWindow
        popup_calls: list[int] = []
        monkeypatch.setattr(
            tab._workspace,
            "createPopupMenu",
            lambda: (popup_calls.append(1), None)[1],
        )
        ctx_ev = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse,
            _vp_point(canvas, 270.0, 190.0),
            canvas.viewport().mapToGlobal(_vp_point(canvas, 270.0, 190.0)),
        )
        canvas.contextMenuEvent(ctx_ev)
        assert ctx_ev.isAccepted() is True
        assert popup_calls == []
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_real_qmenu_exec_close_then_immediate_lpm_drag(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Real QMenu.exec() nested loop opened from creation mode closes cleanly for LPM drag."""
    pdf = create_multipage_pdf(tmp_path / "real_menu.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        win.resize(1200, 800)
        win.show()
        tab = win._viewer_tab
        tab.open_document(pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()
        canvas = tab._canvas

        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=140.0,
                y=160.0,
                width=120.0,
                height=70.0,
            )
        )
        tab.set_mode(ViewerMode.RECT)

        def _dismiss_active_popup() -> None:
            popup = QApplication.activePopupWidget()
            if popup is not None:
                popup.close()

        QTimer.singleShot(25, _dismiss_active_popup)
        _right_click_scene(canvas, 200.0, 195.0)
        qapp.processEvents()

        assert canvas.mode is ViewerMode.SELECT
        assert canvas._annotation_items[a_uid].isSelected() is True
        _lpm_drag_scene(canvas, (200.0, 195.0), (260.0, 235.0))
        moved = tab.session.get_annotation(a_uid)
        assert moved is not None
        assert moved.spec.x == pytest.approx(200.0, abs=2.0)
        assert moved.spec.y == pytest.approx(200.0, abs=2.0)
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_unselected_thin_objects_and_callout_leader_hit_margin(qapp: QApplication) -> None:
    """Thin unselected lines/measurements/callout leaders/underlines are easy to hit."""
    _ = qapp
    for zoom in (0.5, 1.0, 2.0):
        # Thin 1pt LINE -> 6 screen px off centerline still hits
        line_item = TransformableAnnotationItem(
            1,
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(50.0, 100.0), Point2D(250.0, 100.0)),
                line_width=1.0,
            ),
        )
        line_item.set_view_zoom(zoom)
        assert line_item.shape().contains(QPointF(150.0, 100.0 + 6.0 / zoom)) is True

        # Thin 1pt DISTANCE measurement -> 6 screen px off centerline still hits
        meas_item = SelectableMeasurementItem(
            2,
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50.0, 150.0), Point2D(250.0, 150.0)),
                unit=MeasureUnit.M,
                line_width=1.0,
            ),
        )
        meas_item.set_view_zoom(zoom)
        assert meas_item.shape().contains(QPointF(150.0, 150.0 + 6.0 / zoom)) is True

        # Unselected CALLOUT leader line is clickable outside the text box
        callout = TransformableAnnotationItem(
            3,
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.CALLOUT,
                x=200.0,
                y=100.0,
                width=120.0,
                height=44.0,
                text="Callout",
                anchor=Point2D(80.0, 200.0),
            ),
        )
        callout.set_view_zoom(zoom)
        # Midpoint along leader from anchor (80, 200) to box center (260, 122)
        assert callout.shape().contains(QPointF(170.0, 161.0)) is True

        # Thin box-based UNDERLINE gets comfortable hit height
        underline = TransformableAnnotationItem(
            4,
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.UNDERLINE,
                x=50.0,
                y=240.0,
                width=150.0,
                height=2.0,
            ),
        )
        underline.set_view_zoom(zoom)
        assert underline.shape().contains(QPointF(125.0, 240.5 + 5.0 / zoom)) is True

        # Stamp unselected shape still excludes rotate handle
        stamp = TransformableStampItem(
            5,
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(
                    page_number=1, x=80.0, y=80.0, width=140.0, height=56.0
                ),
            ),
        )
        stamp.set_view_zoom(zoom)
        assert stamp.shape().contains(stamp._handle_center(HandleRole.ROTATE)) is False
