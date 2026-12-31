"""UI tests for Office/PDF-XChange Ribbon, File Backstage, single-item flatten & native beta."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationStatus,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.viewer import ViewerMode
from tests.fixtures.pdf_factory import create_image_heavy_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_file_backstage_ribbon_view_and_processing_entrypoints(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "office.pdf", num_pages=2)
    win = MainWindow(lang="pl")
    try:
        assert win._ribbon.count() == 4
        assert win._ribbon.tabText(0) == tr("ribbon_home", "pl")
        assert win._ribbon.tabText(1) == tr("ribbon_comment", "pl")
        assert win._ribbon.tabText(2) == tr("ribbon_measure", "pl")
        assert win._ribbon.tabText(3) == tr("ribbon_view", "pl")
        assert win._file_btn.objectName() == "fileTabButton"
        assert win.minimumSizeHint().height() <= 600

        # Open File Backstage & verify sections
        win.open_backstage(0)
        assert win._main_stack.currentIndex() == 1
        win.close_backstage()
        assert win._main_stack.currentIndex() == 0

        # Create a new blank PDF via Backstage
        win._on_backstage_new_blank(595.28, 841.89, 2)
        assert win._main_stack.currentIndex() == 0
        assert win._viewer_tab.session.page_count == 2
        assert win._viewer_tab.session.is_untitled_blank is True

        # Open real PDF -> Process Current pre-fills it
        win._viewer_tab.open_document(pdf)
        win.open_processing_for_current_doc(1)
        assert win._tabs.currentIndex() == 1
        assert win._ribbon_processing.isHidden() is False
        assert Path(win._comp_in.text()) == pdf

        # Process Standalone clears inputs
        win.open_processing_standalone(1)
        assert win._tabs.currentIndex() == 1
        assert win._comp_in.text() == ""
        assert win._proc_preview_pane.current_path is None
    finally:
        win._proc_preview_pane.close_document()
        win._viewer_tab.close_all_documents()
        win.close()


def test_single_element_flatten_with_undo_and_pdf_export(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_multipage_pdf(tmp_path / "single_flat.pdf", num_pages=1)
    out = tmp_path / "single_flat_out.pdf"
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        tab.open_document(pdf)
        m1 = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(40, 80), Point2D(180, 80)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(1.0),
            )
        )
        a1 = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.NOTE,
                x=60,
                y=140,
                width=24,
                height=24,
                text="Still editable",
            )
        )
        assert len(tab.session.all_measurements()) == 1
        assert len(tab.session.all_annotations()) == 1

        # Select ONLY the measurement and flatten it
        tab.set_mode(ViewerMode.SELECT)
        tab._canvas.select_overlay("measurement", m1)
        assert tab.flatten_selected_element() is True
        assert len(tab.session.all_measurements()) == 0
        assert len(tab.session.all_flattened_overlays()) == 1
        assert len(tab.session.all_annotations()) == 1

        # Undo restores measurement back to editable state
        tab.undo_stack.undo()
        assert len(tab.session.all_measurements()) == 1
        assert len(tab.session.all_flattened_overlays()) == 0

        # Redo re-flattens and export verifies only NOTE remains as annotation
        tab.undo_stack.redo()
        res = tab.save_annotated_copy(out, flatten=False)
        assert res.status is OperationStatus.SUCCESS
        assert res.metrics["single_items_flattened"] == 1
        with pymupdf.open(out) as doc:
            annots = list(doc[0].annots() or [])
            assert len(annots) == 1
            assert a1 > 0
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_compress_slider_live_estimate_and_experimental_native_toggle(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    img_pdf = create_image_heavy_pdf(tmp_path / "slider.pdf")
    win = MainWindow(lang="pl")
    try:
        win.send_pdf_to_tool("compress", img_pdf)
        win._comp_quality_slider.setValue(35)
        win._update_compression_estimate()
        assert "→" in win._comp_estimate_lbl.text()

        # Max size toggle updates estimate label hint
        win._comp_use_max_size.setChecked(True)
        win._update_compression_estimate()
        assert win._comp_estimate_lbl.text() == tr("compress_target_hint", "pl")

        # Experimental native PDF editing toggle off by default
        tab = win._viewer_tab
        assert tab._experimental_native_enabled is False
        tab.open_document(img_pdf)
        tab.set_experimental_native_enabled(True)
        tab._native_objects_btn.setChecked(True)
        # Area-detection mode does NOT dump overlays across the whole page before drag
        assert len(tab._canvas._native_items) == 0
        tab.detect_native_in_area((0.0, 0.0, 595.0, 842.0))
        assert len(tab._canvas._native_items) >= 1
        tab.set_experimental_native_enabled(False)
        assert len(tab._canvas._native_items) == 0

        # Compact 3-row ToolButtonTextBesideIcon used in Narzędzia across all tabs
        assert (
            tab._pan_btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
    finally:
        win._proc_preview_pane.close_document()
        win._viewer_tab.close_all_documents()
        win.close()
