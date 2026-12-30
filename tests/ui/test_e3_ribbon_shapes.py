"""UI tests for PDF-XChange 4-tab Ribbon, ruler icon, shapes, angle tool, and style memory."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QGraphicsScene

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    CustomShapeLibrary,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.preferences import AppPreferences
from pedro_editor.ui.viewer import PdfViewerTab, ViewerMode
from pedro_editor.ui.viewer.shape_dialog import compute_shape_size_pt
from pedro_editor.ui.viewer.transform_handles import SelectableMeasurementItem
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_ruler_icon_and_ribbon_4_tabs_with_pdf_processing(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    assert not get_icon("calibrate", dark=False, size=18).isNull()
    assert not get_icon("calibrate", dark=True, size=18).isNull()
    assert not get_icon("angle", dark=False, size=18).isNull()
    assert not get_icon("cloud", dark=True, size=18).isNull()

    pdf = create_multipage_pdf(tmp_path / "ribbon.pdf", num_pages=2)
    win = MainWindow(lang="pl")
    try:
        assert win._ribbon.count() == 4
        assert win._ribbon.tabText(0) == tr("ribbon_home", "pl")
        assert win._ribbon.tabText(1) == tr("ribbon_view", "pl")
        assert win._ribbon.tabText(2) == tr("ribbon_comment", "pl")
        assert win._ribbon.tabText(3) == tr("ribbon_measure", "pl")
        assert win._tabs.tabBar().isVisible() is False
        assert win.minimumSizeHint().height() <= 600

        win.set_language("en")
        assert win._ribbon.tabText(0) == tr("ribbon_home", "en")
        assert win._ribbon.tabText(1) == tr("ribbon_view", "en")
        assert win._ribbon.tabText(3) == tr("ribbon_measure", "en")

        # Open PDF in viewer, then launch PDF Processing from File Backstage -> auto-prefills
        win._viewer_tab.open_document(pdf)
        win.open_processing_for_current_doc(1)
        assert win._tabs.currentIndex() == 1
        assert Path(win._comp_in.text()) == pdf
        assert win._comp_out.text().endswith("_compressed.pdf")

        # Switch back to Measure ribbon -> returns to Viewer tab
        win._ribbon.setCurrentIndex(3)
        assert win._tabs.currentIndex() == 0
    finally:
        win._viewer_tab.close_document()
        win.close()


def test_exact_shape_size_math_and_custom_shape_save_reuse(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    cal_50 = ScaleCalibration.from_ratio(50.0)
    w_pt, h_pt = compute_shape_size_pt(2.5, 1.0, "m", cal_50)
    # 2.5 m = 2500 mm; at 1:50, 1 pt = (25.4/72)*50 mm = 17.6389 mm -> ~141.73 pt
    assert w_pt == pytest.approx(2500.0 / cal_50.mm_per_point, rel=1e-3)
    assert h_pt == pytest.approx(1000.0 / cal_50.mm_per_point, rel=1e-3)
    assert compute_shape_size_pt(120.0, 60.0, "pt", cal_50) == (120.0, 60.0)

    pdf = create_large_format_a0_pdf(tmp_path / "shapes.pdf")
    lib = CustomShapeLibrary(storage_path=tmp_path / "shapes.json")
    tab = PdfViewerTab(lang="pl", custom_shapes=lib)
    try:
        tab.open_document(pdf)
        # Insert hexagon by exact dimensions
        hex_uid = tab.insert_shape_by_params("polygon", 120.0, 100.0, sides=6)
        hex_spec = tab.session.get_annotation(hex_uid).spec
        assert hex_spec.kind is AnnotationKind.POLYGON
        assert len(hex_spec.points) == 6

        # Save selected hexagon into custom shapes library and re-insert
        tab._canvas.select_overlay("annotation", hex_uid)
        saved = tab.save_selected_as_custom_shape("Hex Custom")
        assert saved is not None
        assert lib.get_shape("Hex Custom") is not None

        re_uid = tab.insert_shape_by_params("custom", 80.0, 80.0, custom_shape_name="Hex Custom")
        re_spec = tab.session.get_annotation(re_uid).spec
        assert re_spec.custom_shape_name == "Hex Custom"
        assert len(re_spec.points) == 6
    finally:
        tab.close_document()
        tab.close()


def test_angle_canvas_item_and_tool_style_persistence(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    # Angle overlay displays degrees
    scene = QGraphicsScene()
    ang_spec = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.ANGLE,
        points=(Point2D(100, 50), Point2D(50, 50), Point2D(50, 100)),
        unit=MeasureUnit.M,
        calibration=ScaleCalibration.from_ratio(1.0),
    )
    ang_item = SelectableMeasurementItem(uid=1, spec=ang_spec)
    scene.addItem(ang_item)
    assert ang_item._label_text == "90.0°"

    # Tool style persistence via AppPreferences
    ini = tmp_path / "styles.ini"
    qs = QSettings(str(ini), QSettings.Format.IniFormat)
    prefs = AppPreferences(settings=qs)
    pdf = create_large_format_a0_pdf(tmp_path / "style.pdf")
    tab = PdfViewerTab(lang="pl", preferences=prefs)
    try:
        tab.open_document(pdf)
        line_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(20, 20), Point2D(120, 20)),
                color=(0.1, 0.2, 0.8),
                line_width=4.0,
            )
        )
        tab.set_mode(ViewerMode.SELECT)
        tab._canvas.select_overlay("annotation", line_uid)
        tab._annot_line_width_spin.setValue(5.5)
        tab._apply_annotation_colors(color=(0.0, 0.6, 0.2))
        saved_styles = prefs.get_tool_styles()
        assert saved_styles["line"]["line_width"] == pytest.approx(5.5)
        assert saved_styles["line"]["color"] == pytest.approx([0.0, 0.6, 0.2])
    finally:
        tab.close_document()
        tab.close()
