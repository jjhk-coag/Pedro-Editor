"""Headless tests for the tiled A1/A0 PDF Viewer, cache, overlays, and non-destructive save."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QListView

from pedro_editor.core import (
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationStatus,
    Point2D,
    ScaleCalibration,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    get_preset_stamp_text,
)
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.viewer import PdfTileCache, PdfViewerTab, ViewerMode
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    """Reuse or create a single offscreen QApplication instance for viewer tests."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_tile_cache_a0_clipped_rendering_lru_eviction_and_thumbnails(tmp_path: Path) -> None:
    """PdfTileCache renders clipped A0 tiles at 2.0 zoom, evicts LRU entries, and caches thumbs."""
    a0_pdf = create_large_format_a0_pdf(tmp_path / "sheet_a0.pdf")
    # Small budget fits ~1 full 512x512 RGB tile (512 * 512 * 3 = 786,432 bytes)
    # so inserting additional tiles MUST trigger LRU eviction.
    cache = PdfTileCache(max_memory_bytes=1_000_000, tile_size=512, max_thumbnails=2)

    with pymupdf.open(a0_pdf) as doc:
        page = doc[0]
        doc_key = "a0-test"

        t0 = cache.get_tile(page, doc_key, 0, zoom=2.0, tile_col=0, tile_row=0)
        assert t0 is not None
        assert not t0.isNull()
        assert t0.width() <= 512
        assert t0.height() <= 512
        assert cache.misses == 1
        assert cache.hits == 0

        # Second fetch of the same tile must hit cache.
        t0_again = cache.get_tile(page, doc_key, 0, zoom=2.0, tile_col=0, tile_row=0)
        assert t0_again is not None
        assert cache.hits == 1
        assert cache.misses == 1

        # Fetch additional tiles to exceed max_memory_bytes and force LRU eviction.
        t1 = cache.get_tile(page, doc_key, 0, zoom=2.0, tile_col=1, tile_row=0)
        t2 = cache.get_tile(page, doc_key, 0, zoom=2.0, tile_col=2, tile_row=0)
        assert t1 is not None and t2 is not None
        assert cache.evictions >= 2
        assert cache.current_bytes <= cache.max_memory_bytes
        assert cache.tile_count == 1

        # Out-of-bounds tile returns None safely.
        assert cache.get_tile(page, doc_key, 0, zoom=2.0, tile_col=999, tile_row=999) is None

        # Thumbnail generation respects max_dim and thumbnail LRU bound.
        thumb0 = cache.get_thumbnail(page, doc_key, 0, max_dim=140)
        assert not thumb0.isNull()
        assert max(thumb0.width(), thumb0.height()) <= 141
        assert cache.thumbnail_count == 1

        cache.clear()
        assert cache.tile_count == 0
        assert cache.thumbnail_count == 0
        assert cache.current_bytes == 0


def test_viewer_tab_navigation_zoom_and_retranslation(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """PdfViewerTab loads multi-page & A0 PDFs, navigates pages, zooms, and retranslates live."""
    _ = qapp
    multi_pdf = create_multipage_pdf(tmp_path / "multi.pdf", num_pages=4)
    a0_pdf = create_large_format_a0_pdf(tmp_path / "a0.pdf")

    tab = PdfViewerTab(lang="pl")
    try:
        assert tab.open_document(multi_pdf) == 4
        assert tab.current_page_index == 0
        assert tab._thumbnails._list.count() == 4

        tab.go_to_page(2)
        assert tab.current_page_index == 2
        assert tab._page_spin.value() == 3

        # Out-of-range navigation is ignored cleanly.
        tab.go_to_page(99)
        assert tab.current_page_index == 2

        # Zoom clamping and helpers.
        tab._canvas.set_zoom(1.5)
        assert tab._canvas.zoom_factor == pytest.approx(1.5)
        tab._canvas.zoom_in()
        assert tab._canvas.zoom_factor > 1.5
        tab._canvas.zoom_out()
        assert tab._canvas.zoom_factor == pytest.approx(1.5)
        tab._canvas.set_zoom(100.0)
        assert tab._canvas.zoom_factor == pytest.approx(64.0)
        tab._canvas.set_zoom(0.01)
        assert tab._canvas.zoom_factor == pytest.approx(0.05)

        tab._canvas.fit_width()
        tab._canvas.fit_page()

        # Live PL -> EN retranslation updates controls and preset labels.
        assert tab._open_btn.text() == tr("viewer_open_pdf", "pl")
        assert tab._stamp_preset_combo.itemText(0) == get_preset_stamp_text(
            StampPreset.APPROVED, "pl"
        )
        tab.retranslate_ui("en")
        assert tab._open_btn.text() == tr("viewer_open_pdf", "en")
        assert tab._stamp_preset_combo.itemText(0) == get_preset_stamp_text(
            StampPreset.APPROVED, "en"
        )

        # Open A0 PDF and ensure clean replacement.
        assert tab.open_document(a0_pdf) == 1
        assert tab.current_page_index == 0
        assert "mm" in tab._doc_info_label.text()

        # Mode switch works cleanly.
        tab.set_mode(ViewerMode.AREA)
        assert tab._canvas.mode is ViewerMode.AREA
    finally:
        tab.close_document()
        tab.close()


def test_viewer_tab_end_to_end_measure_stamp_save_and_flatten(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Full workflow: calibrate 1:50, add distance/area/stamp, save unflattened & flattened."""
    _ = qapp
    src_pdf = create_large_format_a0_pdf(tmp_path / "plan.pdf")
    original_bytes = src_pdf.read_bytes()

    unflat_out = tmp_path / "plan_annotated.pdf"
    flat_out = tmp_path / "plan_flattened.pdf"

    tab = PdfViewerTab(lang="pl")
    try:
        assert tab.open_document(src_pdf) == 1
        cal = ScaleCalibration.from_ratio(50.0)
        tab.set_calibration(cal)
        tab.set_unit(MeasureUnit.M)

        dist_spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(200.0, 200.0), Point2D(483.46, 200.0)),
            unit=MeasureUnit.M,
            calibration=cal,
        )
        area_spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.AREA,
            points=(
                Point2D(200.0, 350.0),
                Point2D(483.46, 350.0),
                Point2D(483.46, 633.46),
                Point2D(200.0, 633.46),
            ),
            unit=MeasureUnit.M,
            calibration=cal,
        )
        stamp_spec = StampSpec(
            kind=StampKind.PRESET,
            preset=StampPreset.FOR_CONSTRUCTION,
            lang="pl",
            include_date=True,
            signer="inż. Jan Kowalski",
            as_annotation=True,
            placement=StampPlacement(
                page_number=1,
                x=600.0,
                y=200.0,
                width=220.0,
                height=90.0,
                rotation=0.0,
                opacity=0.85,
            ),
        )

        tab.add_measurement(dist_spec)
        tab.add_measurement(area_spec)
        tab.add_stamp(stamp_spec)

        assert len(tab.measurements) == 2
        assert len(tab.stamps) == 1
        assert tab._overlays_list.count() == 3

        # 1. Save unflattened annotated copy -> real PDF annotations present.
        res_unflat = tab.save_annotated_copy(unflat_out, flatten=False)
        assert res_unflat.status is OperationStatus.SUCCESS
        assert unflat_out.is_file()

        with pymupdf.open(unflat_out) as doc:
            annots = list(doc[0].annots() or [])
            # 2 measurements * 2 (geometry + FreeText label) + 1 rubber stamp = 5 annotations
            assert len(annots) == 5

        # 2. Save flattened copy -> no remaining annotations.
        res_flat = tab.save_annotated_copy(flat_out, flatten=True)
        assert res_flat.status is OperationStatus.SUCCESS
        assert flat_out.is_file()
        assert res_flat.metrics.get("flattened") is True

        with pymupdf.open(flat_out) as doc:
            annots_flat = list(doc[0].annots() or [])
            assert len(annots_flat) == 0

        # Original input file MUST remain byte-for-byte untouched.
        assert src_pdf.read_bytes() == original_bytes
    finally:
        tab.close_document()
        tab.close()


def test_zoom_at_anchors_scene_point(qapp: QApplication, tmp_path: Path) -> None:
    """zoom_at keeps the scene coordinate under viewport_pos pinned without jumping."""
    _ = qapp
    a0_pdf = create_large_format_a0_pdf(tmp_path / "anchor.pdf")
    tab = PdfViewerTab(lang="en")
    try:
        tab.resize(900, 600)
        tab.show()
        qapp.processEvents()
        tab.open_document(a0_pdf)
        tab._canvas.set_zoom(1.0)
        qapp.processEvents()

        vp_pos = QPointF(220.0, 180.0)
        scene_before = tab._canvas.mapToScene(vp_pos.toPoint())
        tab._canvas.zoom_at(2.0, vp_pos)
        qapp.processEvents()
        scene_after = tab._canvas.mapToScene(vp_pos.toPoint())

        assert tab._canvas.zoom_factor == pytest.approx(2.0)
        assert abs(scene_after.x() - scene_before.x()) <= 2.5
        assert abs(scene_after.y() - scene_before.y()) <= 2.5
    finally:
        tab.close_document()
        tab.close()


def test_session_in_memory_page_ops_and_dirty_flag(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """In-memory rotate/move/delete never touch the source PDF and export cleanly."""
    _ = qapp
    src_pdf = create_multipage_pdf(tmp_path / "multi_ops.pdf", num_pages=3)
    original_bytes = src_pdf.read_bytes()
    out_pdf = tmp_path / "multi_ops_out.pdf"

    tab = PdfViewerTab(lang="en")
    try:
        assert tab.open_document(src_pdf) == 3
        assert tab.session.is_dirty is False
        assert not tab._save_btn.text().endswith("*")

        tab.rotate_current_page(90)
        assert tab.session.is_dirty is True
        assert tab._save_btn.text().endswith("*")
        assert "*" in tab._doc_info_label.text()

        tab.move_current_page(1)
        assert tab.current_page_index == 1

        tab.delete_current_page()
        assert tab.page_count == 2

        res = tab.save_annotated_copy(out_pdf)
        assert res.status is OperationStatus.SUCCESS
        assert out_pdf.is_file()
        with pymupdf.open(out_pdf) as out_doc:
            assert out_doc.page_count == 2

        # Source PDF remains byte-for-byte untouched.
        assert src_pdf.read_bytes() == original_bytes
    finally:
        tab.close_document()
        tab.close()


def test_properties_panel_hidden_auto_opens_and_live_edits(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Properties panel starts hidden, auto-opens on edit_element, and updates live."""
    _ = qapp
    src_pdf = create_large_format_a0_pdf(tmp_path / "props.pdf")
    tab = PdfViewerTab(lang="en")
    try:
        assert tab._properties_panel.isHidden() is True
        assert tab._toggle_props_btn.isChecked() is False
        assert tab._canvas.mode is ViewerMode.SELECT

        tab.open_document(src_pdf)
        stamp_spec = StampSpec(
            kind=StampKind.TEXT,
            text="INITIAL",
            lang="en",
            signer="Alice",
            placement=StampPlacement(
                page_number=1,
                x=100.0,
                y=100.0,
                width=180.0,
                height=72.0,
                rotation=0.0,
                opacity=0.85,
            ),
        )
        stamp_uid = tab.add_stamp(stamp_spec)

        # Auto-open via edit_element (same slot connected to canvas double-click)
        tab.edit_element("stamp", stamp_uid)
        assert tab._properties_panel.isHidden() is False
        assert tab._toggle_props_btn.isChecked() is True
        assert tab._edit_banner.isHidden() is False

        # Live edit stamp controls -> session & canvas update immediately
        tab._stamp_text_edit.setText("UPDATED")
        tab._stamp_text_edit.textEdited.emit("UPDATED")
        tab._stamp_rot_spin.setValue(15.0)
        tab._stamp_width_spin.setValue(240.0)
        updated_stamp = tab.session.get_stamp(stamp_uid)
        assert updated_stamp is not None
        assert updated_stamp.spec.text == "UPDATED"
        assert updated_stamp.spec.placement.rotation == pytest.approx(15.0)
        assert updated_stamp.spec.placement.width == pytest.approx(240.0)
        assert tab._canvas._stamp_items[stamp_uid].spec.text == "UPDATED"

        # Add two distance measurements and calibrate from reference real length
        m1_spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(100.0, 200.0), Point2D(200.0, 200.0)),
            unit=MeasureUnit.M,
            calibration=ScaleCalibration.from_ratio(1.0),
        )
        m2_spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(100.0, 300.0), Point2D(300.0, 300.0)),
            unit=MeasureUnit.M,
            calibration=ScaleCalibration.from_ratio(1.0),
        )
        m1_uid = tab.add_measurement(m1_spec)
        m2_uid = tab.add_measurement(m2_spec)

        tab.edit_element("measurement", m1_uid)
        assert tab._meas_edit_group.isHidden() is False
        assert tab._meas_ref_spin.isHidden() is False
        tab._meas_ref_spin.setValue(10.0)
        tab._meas_apply_scale_btn.click()

        updated_m1 = tab.session.get_measurement(m1_uid)
        updated_m2 = tab.session.get_measurement(m2_uid)
        assert updated_m1 is not None and updated_m2 is not None
        # m1 is 100 pt -> 10.0 m; m2 is 200 pt -> 20.0 m
        assert updated_m1.spec.calibration.mm_per_point == pytest.approx(100.0)
        assert updated_m2.spec.calibration.mm_per_point == pytest.approx(100.0)

        # Close properties panel cleanly
        tab._props_close_btn.click()
        assert tab._properties_panel.isHidden() is True
        assert tab._toggle_props_btn.isChecked() is False
    finally:
        tab.close_document()
        tab.close()


def test_dockable_panels_move_float_and_horizontal_thumbs(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Thumbnails and Properties are movable/floatable QDockWidgets supporting all edges."""
    from pedro_editor.ui.app import MainWindow

    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "docks.pdf", num_pages=2)
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)

        thumbs_dock = tab.thumbs_dock
        props_dock = tab.props_dock
        assert isinstance(thumbs_dock, QDockWidget)
        assert isinstance(props_dock, QDockWidget)

        expected_areas = (
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.TopDockWidgetArea
        )
        assert thumbs_dock.allowedAreas() == expected_areas
        assert props_dock.allowedAreas() == expected_areas

        expected_features = (
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        assert (thumbs_dock.features() & expected_features) == expected_features
        assert (props_dock.features() & expected_features) == expected_features

        # Dock properties right and bottom
        tab._workspace.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, props_dock)
        assert tab._workspace.dockWidgetArea(props_dock) == Qt.DockWidgetArea.RightDockWidgetArea
        tab._workspace.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, props_dock)
        assert tab._workspace.dockWidgetArea(props_dock) == Qt.DockWidgetArea.BottomDockWidgetArea

        # Dock thumbnails bottom -> horizontal flow
        tab._workspace.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, thumbs_dock)
        qapp.processEvents()
        assert tab._thumbnails._list.flow() == QListView.Flow.LeftToRight

        # Dock thumbnails back left -> vertical flow
        tab._workspace.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, thumbs_dock)
        qapp.processEvents()
        assert tab._thumbnails._list.flow() == QListView.Flow.TopToBottom

        # Visibility persists across tab switch
        tab.set_properties_visible(True)
        win._tabs.setCurrentIndex(1)
        qapp.processEvents()
        win._tabs.setCurrentIndex(0)
        qapp.processEvents()
        assert tab._toggle_props_btn.isChecked() is True
        assert props_dock.isHidden() is False
    finally:
        win._viewer_tab.close_document()
        win.close()


def test_stamp_place_switches_to_select_and_unified_scale_propagation(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Placing a stamp selects it; scale changes apply uniformly across all measurement kinds."""
    _ = qapp
    src_pdf = create_large_format_a0_pdf(tmp_path / "scale_all.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(src_pdf)

        # Placing a stamp switches to SELECT and selects the new item immediately
        tab.set_mode(ViewerMode.STAMP)
        tab._on_stamp_place_requested(Point2D(300.0, 300.0))
        assert tab._canvas.mode is ViewerMode.SELECT
        assert len(tab.stamps) == 1
        placed_uid = next(iter(tab._canvas._stamp_items))
        assert tab._canvas._stamp_items[placed_uid].isSelected() is True

        # Add distance, polyline, and area at default 1:1
        d_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(100.0, 100.0), Point2D(200.0, 100.0)),
                unit=MeasureUnit.M,
                calibration=tab.calibration,
            )
        )
        p_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(100.0, 200.0), Point2D(200.0, 200.0), Point2D(200.0, 250.0)),
                unit=MeasureUnit.M,
                calibration=tab.calibration,
            )
        )
        a_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.AREA,
                points=(
                    Point2D(300.0, 100.0),
                    Point2D(400.0, 100.0),
                    Point2D(400.0, 200.0),
                    Point2D(300.0, 200.0),
                ),
                unit=MeasureUnit.M,
                calibration=tab.calibration,
            )
        )

        # Changing scale preset combo updates whole file immediately
        idx_1_50 = tab._scale_combo.findData(50.0)
        assert idx_1_50 >= 0
        tab._scale_combo.setCurrentIndex(idx_1_50)
        assert tab.calibration.scale_ratio == pytest.approx(50.0)
        assert "1:50" in tab._doc_info_label.text()
        assert tab.session.get_measurement(d_uid).spec.calibration.scale_ratio == pytest.approx(
            50.0
        )
        assert tab.session.get_measurement(p_uid).spec.calibration.scale_ratio == pytest.approx(
            50.0
        )
        assert tab.session.get_measurement(a_uid).spec.calibration.scale_ratio == pytest.approx(
            50.0
        )

        # Calibrating via distance reference length propagates to existing + new polyline & area
        tab.edit_element("measurement", d_uid)
        tab._meas_ref_spin.setValue(10.0)
        tab._meas_apply_scale_btn.click()

        assert tab.calibration.mm_per_point == pytest.approx(100.0)
        assert tab.session.get_measurement(p_uid).spec.calibration.mm_per_point == pytest.approx(
            100.0
        )
        assert tab.session.get_measurement(a_uid).spec.calibration.mm_per_point == pytest.approx(
            100.0
        )

        # Newly created polyline uses the canvas's unified file calibration
        assert tab._canvas._calibration.mm_per_point == pytest.approx(100.0)

        # Measurement drag signal updates session state
        moved_spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(150.0, 100.0), Point2D(250.0, 100.0)),
            unit=MeasureUnit.M,
            calibration=tab.calibration,
        )
        tab._canvas.measurement_changed.emit(d_uid, moved_spec)
        assert tab.session.get_measurement(d_uid).spec.points[0].x == pytest.approx(150.0)
    finally:
        tab.close_document()
        tab.close()
