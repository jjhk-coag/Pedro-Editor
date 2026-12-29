"""Tests for Phase 1 editor UX fixes (CAD snap, Escape, comments, Copy/Dup) & Task 14 UI/UX."""

from __future__ import annotations

import math
import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsSceneMouseEvent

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
    apply_measurements,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.preferences import AppPreferences, ThemeMode
from pedro_editor.ui.shortcuts_dialog import ShortcutsDialog
from pedro_editor.ui.theme import build_stylesheet, resolve_effective_theme
from pedro_editor.ui.viewer import PdfViewerTab, ViewerMode
from pedro_editor.ui.viewer.transform_handles import (
    GridSnapMode,
    SelectableMeasurementItem,
    TransformableAnnotationItem,
    TransformableRedactionItem,
    TransformableStampItem,
    snap_rect_to_edges,
    snap_rotation_angle,
    snap_translation_to_grid,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_measurement_comment_rendered_in_pdf_and_canvas(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    src = create_large_format_a0_pdf(tmp_path / "comment_src.pdf")
    dst = tmp_path / "comment_out.pdf"
    spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(100.0, 100.0), Point2D(250.0, 100.0)),
        unit=MeasureUnit.M,
        calibration=ScaleCalibration.from_ratio(50.0),
        comment="Sciana nosna",
    )

    # Canvas label includes comment and expands height for multiline
    scene = QGraphicsScene()
    item = SelectableMeasurementItem(uid=1, spec=spec)
    scene.addItem(item)
    assert "Sciana nosna" in item._label_text
    assert "\n" in item._label_text
    assert item._label_rect.height() > 20.0

    # Exported PDF FreeText callout contains the visible comment
    apply_measurements(src, dst, [spec])
    with pymupdf.open(dst) as doc:
        page = doc[0]
        annots = list(page.annots() or [])
        contents = [a.info.get("content", "") for a in annots]
        assert any("Sciana nosna" in c for c in contents)


def test_rotation_snap_default_10_deg_and_annotation_rotation(qapp: QApplication) -> None:
    _ = qapp
    assert snap_rotation_angle(14.0, shift_held=True) == pytest.approx(10.0)
    assert snap_rotation_angle(16.0, shift_held=True) == pytest.approx(20.0)
    assert snap_rotation_angle(-24.0, shift_held=True) == pytest.approx(-20.0)

    # TEXT annotation supports interactive rotation with Shift 10° snap
    scene = QGraphicsScene()
    spec = AnnotationSpec(
        page_number=1,
        kind=AnnotationKind.TEXT,
        x=100.0,
        y=100.0,
        width=120.0,
        height=40.0,
        text="Rotated note",
        rotation=0.0,
    )
    item = TransformableAnnotationItem(uid=5, spec=spec)
    scene.addItem(item)
    item.setSelected(True)
    rot_pt = item._rotate_handle_pos()
    center = item._box_center()

    emitted: list[AnnotationSpec] = []
    item.spec_changed.connect(lambda _uid, updated: emitted.append(updated))

    press = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
    press.setButton(Qt.MouseButton.LeftButton)
    press.setPos(rot_pt)
    press.setScenePos(rot_pt)
    item.mousePressEvent(press)

    # Drag to ~22° clockwise -> Shift snaps to 20°
    rad = math.radians(22.0 - 90.0)
    drag_pt = QPointF(center.x() + math.cos(rad) * 60.0, center.y() + math.sin(rad) * 60.0)
    move = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
    move.setModifiers(Qt.KeyboardModifier.ShiftModifier)
    move.setScenePos(drag_pt)
    item.mouseMoveEvent(move)

    release = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseRelease)
    release.setButton(Qt.MouseButton.LeftButton)
    release.setScenePos(drag_pt)
    item.mouseReleaseEvent(release)

    assert len(emitted) == 1
    assert emitted[0].rotation == pytest.approx(20.0)


def test_cad_grid_snap_object_vs_global_and_magnetic_edge_snap() -> None:
    # OBJECT mode rotated 30°: drag 23 pt along base (parallel) & 11 pt perpendicular
    rad = math.radians(30.0)
    dx = 23.0 * math.cos(rad) - 11.0 * math.sin(rad)
    dy = 23.0 * math.sin(rad) + 11.0 * math.cos(rad)
    sdx, sdy = snap_translation_to_grid(
        (10.0, 10.0), dx, dy, angle_deg=30.0, mode=GridSnapMode.OBJECT, step=10.0
    )
    # Rotate snapped delta back by -30° -> exact (20, 10)
    u = sdx * math.cos(rad) + sdy * math.sin(rad)
    v = -sdx * math.sin(rad) + sdy * math.cos(rad)
    assert u == pytest.approx(20.0, abs=1e-4)
    assert v == pytest.approx(10.0, abs=1e-4)

    # GLOBAL mode snaps target origin directly to multiples of 10 pt
    gdx, gdy = snap_translation_to_grid(
        (13.0, 27.0), 10.0, 10.0, angle_deg=30.0, mode=GridSnapMode.GLOBAL, step=10.0
    )
    assert 13.0 + gdx == pytest.approx(20.0)
    assert 27.0 + gdy == pytest.approx(40.0)

    # Magnetic edge snapping aligns left edge to neighbor's right edge & returns guides
    # (vertical snap x=100, horizontal bottom alignment y=80)
    moving = QRectF(104.0, 50.0, 60.0, 30.0)
    other = QRectF(0.0, 40.0, 100.0, 40.0)
    ex, ey, guides = snap_rect_to_edges(moving, [other], threshold=8.0)
    assert ex == pytest.approx(-4.0)
    assert ey == pytest.approx(0.0)
    assert len(guides) == 2

    # Far away -> no snap
    far_x, far_y, far_guides = snap_rect_to_edges(
        moving.translated(200.0, 200.0), [other], threshold=8.0
    )
    assert (far_x, far_y) == (0.0, 0.0)
    assert far_guides == []


def test_escape_cancels_active_drag_and_rotation_all_items(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "esc.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)

        s_uid = tab.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(page_number=1, x=100, y=100, width=120, height=60),
            )
        )
        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(200, 200), Point2D(300, 200)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(1.0),
            )
        )
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=50,
                y=260,
                width=120,
                height=40,
                text="Hello",
            )
        )
        r_uid = tab.add_redaction(
            RedactionBox(page_number=1, x=260, y=260, width=80, height=30)
        )

        items = (
            tab._canvas._stamp_items[s_uid],
            tab._canvas._measurement_items[m_uid],
            tab._canvas._annotation_items[a_uid],
            tab._canvas._redaction_items[r_uid],
        )
        assert isinstance(items[0], TransformableStampItem)
        assert isinstance(items[1], SelectableMeasurementItem)
        assert isinstance(items[2], TransformableAnnotationItem)
        assert isinstance(items[3], TransformableRedactionItem)

        for item in items:
            item.setSelected(True)
            changed: list[object] = []
            item.spec_changed.connect(lambda _u, s, c=changed: c.append(s))
            press = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMousePress)
            press.setButton(Qt.MouseButton.LeftButton)
            pos = item.scene_content_rect().center()
            press.setPos(item.mapFromScene(pos))
            press.setScenePos(pos)
            item.mousePressEvent(press)

            move = QGraphicsSceneMouseEvent(QGraphicsSceneMouseEvent.Type.GraphicsSceneMouseMove)
            move.setScenePos(QPointF(pos.x() + 50.0, pos.y() + 40.0))
            item.mouseMoveEvent(move)

            esc = QKeyEvent(
                QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
            )
            tab._canvas.keyPressEvent(esc)
            assert changed == []
    finally:
        tab.close_document()
        tab.close()


def test_select_mode_single_click_props_sync_copy_duplicate_and_no_label_override(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "sync.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        assert tr("viewer_mode_select", "pl") == "Zaznaczanie"
        assert not hasattr(tab, "_meas_label_edit")

        tab.open_document(pdf)
        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50, 50), Point2D(150, 50)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(50.0),
            )
        )
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=200,
                y=50,
                width=120,
                height=40,
                text="Note A",
            )
        )

        # In SELECT mode single-click immediately updates Properties target
        tab.set_mode(ViewerMode.SELECT)
        tab._canvas.select_overlay("measurement", m_uid)
        assert tab._editing_target == ("measurement", m_uid)

        tab._canvas.select_overlay("annotation", a_uid)
        assert tab._editing_target == ("annotation", a_uid)

        tab._canvas._scene.clearSelection()
        assert tab._editing_target is None

        # Outside SELECT mode single selection does NOT change Properties target
        tab.set_mode(ViewerMode.PAN)
        tab._canvas.select_overlay("measurement", m_uid)
        assert tab._editing_target is None
        # Double-click / edit_element opens & switches Properties target
        tab.edit_element("measurement", m_uid)
        assert tab._editing_target == ("measurement", m_uid)

        # Copy + Paste & Duplicate
        tab.set_mode(ViewerMode.SELECT)
        tab._canvas.select_overlay("annotation", a_uid)
        assert tab.copy_selected() == 1
        pasted = tab.paste_from_clipboard()
        assert pasted is not None and pasted[0] == "annotation"
        assert len(tab.annotations) == 2

        dups = tab.duplicate_selected()
        assert len(dups) == 1
        assert len(tab.annotations) == 3
        tab.undo_stack.undo()
        assert len(tab.annotations) == 2
    finally:
        tab.close_document()
        tab.close()


def test_task14_themes_icons_shortcuts_preferences_and_send_to_tool(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    # Theme engine & SVG icon rendering
    assert resolve_effective_theme(ThemeMode.LIGHT) == "light"
    assert resolve_effective_theme(ThemeMode.DARK) == "dark"
    assert "#181B21" in build_stylesheet("dark")
    assert "#F4F6F9" in build_stylesheet("light")
    assert not get_icon("viewer", dark=False, size=18).isNull()
    assert not get_icon("stamp", dark=True, size=18).isNull()

    # Shortcuts dialog instantiates in PL and EN
    for lang in ("pl", "en"):
        dlg = ShortcutsDialog(lang=lang)
        assert dlg._table.rowCount() >= 15
        dlg.close()

    # QSettings persistence round-trip using isolated .ini file
    ini_path = tmp_path / "pedro_test.ini"
    qs = QSettings(str(ini_path), QSettings.Format.IniFormat)
    prefs = AppPreferences(settings=qs)
    prefs.set_theme_mode(ThemeMode.DARK)
    prefs.set_language("en")
    prefs.set_grid_mode("global")
    sample_pdf = create_multipage_pdf(tmp_path / "sample.pdf", num_pages=2)
    prefs.add_recent_file(sample_pdf)

    win = MainWindow(settings=qs)
    try:
        assert win._lang == "en"
        assert win._theme_mode is ThemeMode.DARK
        assert win._dark_theme is True
        assert win._viewer_tab.grid_mode is GridSnapMode.GLOBAL
        assert len(prefs.get_recent_files()) == 1

        # Send-to-tool pre-fills non-destructive output and switches tab
        win.send_pdf_to_tool("compress", sample_pdf)
        assert win._tabs.currentIndex() == 1
        assert Path(win._comp_in.text()) == sample_pdf
        assert win._comp_out.text().endswith("_compressed.pdf")

        win.send_pdf_to_tool("watermark", sample_pdf)
        assert win._tabs.currentIndex() == 8
        assert Path(win._wm_in.text()) == sample_pdf
        assert Path(win._num_in.text()) == sample_pdf
    finally:
        win.close()
