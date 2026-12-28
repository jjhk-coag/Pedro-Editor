"""Comprehensive UI & session tests for Milestone 5 editor features."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    BookmarkEntry,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationStatus,
    Point2D,
    RedactionBox,
    ScaleCalibration,
)
from pedro_editor.ui.viewer import PdfViewerTab
from pedro_editor.ui.viewer.transform_handles import (
    scale_points_in_rect,
    snap_point_to_angle_step,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_snap_point_to_angle_step_and_scale_points_in_rect() -> None:
    anchor = Point2D(0.0, 0.0)
    target = Point2D(100.0, 5.0)  # near 0 deg
    snapped_0 = snap_point_to_angle_step(anchor, target, ctrl_held=True, step_deg=30.0)
    assert snapped_0.y == pytest.approx(0.0, abs=1e-4)
    assert snapped_0.x == pytest.approx((100.0**2 + 5.0**2) ** 0.5, abs=1e-4)

    target_32 = Point2D(86.0, 53.0)  # near 30 deg
    snapped_30 = snap_point_to_angle_step(anchor, target_32, ctrl_held=True, step_deg=30.0)
    assert snapped_30.y / snapped_30.x == pytest.approx(3**0.5 / 3.0, abs=1e-3)

    # Disabled when ctrl_held=False
    assert snap_point_to_angle_step(anchor, target, ctrl_held=False) == target

    pts = (Point2D(10.0, 20.0), Point2D(110.0, 20.0), Point2D(110.0, 70.0))
    scaled = scale_points_in_rect(pts, (10.0, 20.0, 100.0, 50.0), (10.0, 20.0, 200.0, 100.0))
    assert scaled[0] == Point2D(10.0, 20.0)
    assert scaled[1] == Point2D(210.0, 20.0)
    assert scaled[2] == Point2D(210.0, 120.0)


def test_undo_redo_grouping_locking_zorder(qapp: QApplication, tmp_path: Path) -> None:
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "org.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)

        # Page rotate undo/redo
        tab.rotate_current_page(90)
        assert tab.session.pages[0].rotation_delta == 90
        tab.undo_stack.undo()
        assert tab.session.pages[0].rotation_delta == 0
        tab.undo_stack.redo()
        assert tab.session.pages[0].rotation_delta == 90

        # Add two annotations and group them
        a1 = tab.add_annotation(
            AnnotationSpec(
                page_number=1, kind=AnnotationKind.TEXT, x=50, y=50, width=100, height=40, text="A1"
            )
        )
        a2 = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.HIGHLIGHT,
                x=180,
                y=50,
                width=120,
                height=40,
                opacity=0.35,
            )
        )

        # Z-order reorder (a2 starts on top of a1)
        z1_before = tab._canvas._annotation_items[a1].zValue()
        z2_before = tab._canvas._annotation_items[a2].zValue()
        assert z2_before > z1_before

        tab._canvas.select_overlay("annotation", a1)
        tab.change_selected_z_order("front")
        assert (
            tab._canvas._annotation_items[a1].zValue()
            > tab._canvas._annotation_items[a2].zValue()
        )

        # Group both items and verify selecting one selects both
        tab._canvas._annotation_items[a1].setSelected(True)
        tab._canvas._annotation_items[a2].setSelected(True)
        tab.group_selected()
        meta1 = tab.session.get_overlay_meta("annotation", a1)
        meta2 = tab.session.get_overlay_meta("annotation", a2)
        assert meta1 is not None and meta2 is not None
        assert meta1[2] is not None and meta1[2] == meta2[2]

        tab._canvas.select_overlay("annotation", a1)
        assert tab._canvas._annotation_items[a2].isSelected() is True

        # Moving one grouped annotation translates its sibling by the same (dx, dy)
        a1_spec = tab.session.get_annotation(a1).spec
        a2_x_before = tab.session.get_annotation(a2).spec.x
        moved_a1 = AnnotationSpec(
            page_number=a1_spec.page_number,
            kind=a1_spec.kind,
            x=a1_spec.x + 30.0,
            y=a1_spec.y + 15.0,
            width=a1_spec.width,
            height=a1_spec.height,
            text=a1_spec.text,
        )
        tab._canvas.annotation_changed.emit(a1, moved_a1)
        assert tab.session.get_annotation(a2).spec.x == pytest.approx(a2_x_before + 30.0)

        # Lock blocks deletion
        tab.toggle_lock_selected()
        assert tab.session.is_locked("annotation", a1) is True
        tab._on_delete_selected_overlay()
        assert tab.session.get_annotation(a1) is not None

        # Unlock then delete
        tab.toggle_lock_selected()
        assert tab.session.is_locked("annotation", a1) is False
        tab.ungroup_selected()
        assert tab.session.get_overlay_meta("annotation", a1)[2] is None

        # Undo restores group
        tab.undo_stack.undo()
        assert tab.session.get_overlay_meta("annotation", a1)[2] is not None
    finally:
        tab.close_document()
        tab.close()


def test_independent_scale_and_default_scale_recalculation(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    pdf = create_large_format_a0_pdf(tmp_path / "ind_scale.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        cal_1_50 = ScaleCalibration.from_ratio(50.0)
        cal_1_100 = ScaleCalibration.from_ratio(100.0)
        tab.set_default_file_scale(cal_1_50, update_existing=True)

        m_linked = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(50, 50), Point2D(150, 50)),
                unit=MeasureUnit.M,
                calibration=cal_1_50,
            ),
            uses_default_scale=True,
        )
        m_indep = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(50, 100), Point2D(150, 100), Point2D(150, 150)),
                unit=MeasureUnit.M,
                calibration=ScaleCalibration.from_ratio(20.0),
            ),
            uses_default_scale=False,
        )

        # Changing default file scale recalculates linked, preserves independent
        tab.set_default_file_scale(cal_1_100, update_existing=True)
        assert tab.session.get_measurement(m_linked).spec.calibration.scale_ratio == pytest.approx(
            100.0
        )
        assert tab.session.get_measurement(m_indep).spec.calibration.scale_ratio == pytest.approx(
            20.0
        )
    finally:
        tab.close_document()
        tab.close()


def test_clipboard_paste_text_and_image_and_full_export(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf = create_multipage_pdf(tmp_path / "paste.pdf", num_pages=2)
    out = tmp_path / "paste_out.pdf"
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)

        # Paste text
        clipboard = qapp.clipboard()
        clipboard.setText("Pasted note text")
        res_txt = tab.paste_from_clipboard()
        assert res_txt is not None and res_txt[0] == "annotation"
        assert len(tab.annotations) == 1

        # Paste image
        img = QImage(64, 32, QImage.Format.Format_RGBA8888)
        img.fill(0xFFFF0000)
        clipboard.setImage(img)
        res_img = tab.paste_from_clipboard()
        assert res_img is not None and res_img[0] == "stamp"
        assert len(tab.stamps) == 1

        # Add bookmark + redaction
        tab.session.set_bookmarks([BookmarkEntry(level=1, title="Start", page_number=1)])
        tab.add_redaction(
            RedactionBox(page_number=1, x=20, y=20, width=80, height=30, overlay_text="HIDDEN")
        )

        # Export non-destructive copy (unflattened: stamp + text annot stored as annotations)
        save_res = tab.save_annotated_copy(out, flatten=False)
        assert save_res.status is OperationStatus.SUCCESS
        assert out.is_file()
        with pymupdf.open(out) as doc:
            toc = doc.get_toc(simple=True)
            assert any("Start" in row[1] for row in toc)
            annots = list(doc[0].annots() or [])
            assert len(annots) >= 2
    finally:
        tab.close_document()
        tab.close()
