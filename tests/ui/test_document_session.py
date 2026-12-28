"""Unit tests for DocumentSession (in-memory editing, scale persistence, non-destructive export)."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core.exceptions import InvalidInputError, UnsafeOverwriteError
from pedro_editor.core.measure import (
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.core.stamps import StampKind, StampPlacement, StampPreset, StampSpec
from pedro_editor.ui.viewer.document_session import DocumentSession
from tests.fixtures.pdf_factory import create_multipage_pdf


def _distance_spec(
    page_number: int = 1,
    calibration: ScaleCalibration | None = None,
) -> MeasurementSpec:
    return MeasurementSpec(
        page_number=page_number,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(50.0, 100.0), Point2D(250.0, 100.0)),
        unit=MeasureUnit.M,
        calibration=calibration or ScaleCalibration.from_ratio(1.0),
    )


def _stamp_spec(page_number: int = 1) -> StampSpec:
    return StampSpec(
        kind=StampKind.PRESET,
        preset=StampPreset.APPROVED,
        placement=StampPlacement(
            page_number=page_number,
            x=100.0,
            y=150.0,
            width=180.0,
            height=64.0,
            rotation=0.0,
            opacity=0.9,
        ),
        include_date=True,
        date_str="2026-12-28",
        signer="QA Bot",
    )


def test_open_rotate_move_delete_and_last_page_guard(tmp_path: Path) -> None:
    pdf_path = create_multipage_pdf(tmp_path / "sample.pdf", num_pages=3)
    original_bytes = pdf_path.read_bytes()

    session = DocumentSession()
    try:
        session.open(pdf_path)
        assert session.page_count == 3
        assert not session.is_dirty
        assert session.path == pdf_path.resolve()

        uid0 = session.page_uid_at(0)
        uid1 = session.page_uid_at(1)
        uid2 = session.page_uid_at(2)

        # Rotate page 0 in memory
        session.rotate_page(0, 90)
        assert session.is_dirty
        assert session.pages[0].effective_rotation == 90
        assert session.get_pymupdf_page(0).rotation == 90

        # Move page 0 down by 1 -> becomes index 1
        new_idx = session.move_page(0, 1)
        assert new_idx == 1
        assert session.page_uid_at(0) == uid1
        assert session.page_uid_at(1) == uid0
        assert session.page_uid_at(2) == uid2
        assert session.display_index_for_uid(uid0) == 1

        # Out-of-bounds move is a no-op
        assert session.move_page(0, -1) == 0

        # Delete page 1 (uid0) along with its overlays
        session.add_measurement(uid0, _distance_spec())
        session.add_stamp(uid0, _stamp_spec())
        session.add_measurement(uid1, _distance_spec())
        clamped = session.delete_page(1)
        assert clamped == 1
        assert session.page_count == 2
        assert session.display_index_for_uid(uid0) is None
        assert session.measurements_for_page(uid0) == []
        assert session.stamps_for_page(uid0) == []
        assert len(session.measurements_for_page(uid1)) == 1

        # Delete one more page -> 1 remaining
        clamped = session.delete_page(1)
        assert clamped == 0
        assert session.page_count == 1

        # Refuse deleting last remaining page
        with pytest.raises(InvalidInputError):
            session.delete_page(0)

        # Source file on disk is completely untouched
        assert pdf_path.read_bytes() == original_bytes
    finally:
        session.close()
        assert session.doc is None
        assert session.page_count == 0


def test_page_uid_stability_across_reorder_and_delete(tmp_path: Path) -> None:
    pdf_path = create_multipage_pdf(tmp_path / "uid_stability.pdf", num_pages=4)
    session = DocumentSession()
    try:
        session.open(pdf_path)
        uid_p3 = session.page_uid_at(2)
        m = session.add_measurement(uid_p3, _distance_spec(page_number=3))
        s = session.add_stamp(uid_p3, _stamp_spec(page_number=3))

        # Delete page 0 (before uid_p3) and move uid_p3 to front
        session.delete_page(0)
        assert session.display_index_for_uid(uid_p3) == 1
        session.move_page(1, -1)
        assert session.display_index_for_uid(uid_p3) == 0

        assert session.get_measurement(m.uid) is not None
        assert session.get_stamp(s.uid) is not None
        assert [x.uid for x in session.measurements_for_page(uid_p3)] == [m.uid]
        assert [x.uid for x in session.stamps_for_page(uid_p3)] == [s.uid]
    finally:
        session.close()


def test_default_calibration_recalculation_and_metadata_persistence(tmp_path: Path) -> None:
    pdf_path = create_multipage_pdf(tmp_path / "scale.pdf", num_pages=2)
    out_path = tmp_path / "scale_saved.pdf"

    session = DocumentSession()
    try:
        session.open(pdf_path)
        uid0 = session.page_uid_at(0)

        default_cal = ScaleCalibration.from_ratio(1.0)
        custom_cal = ScaleCalibration.from_ratio(20.0)
        m_default = session.add_measurement(
            uid0, _distance_spec(calibration=default_cal), uses_default_scale=True
        )
        m_custom = session.add_measurement(
            uid0, _distance_spec(calibration=custom_cal), uses_default_scale=False
        )

        new_cal = ScaleCalibration.from_ratio(50.0)
        session.set_default_calibration(new_cal, update_existing=True)

        updated_default = session.get_measurement(m_default.uid)
        updated_custom = session.get_measurement(m_custom.uid)
        assert updated_default is not None
        assert updated_custom is not None
        assert updated_default.spec.calibration.mm_per_point == pytest.approx(new_cal.mm_per_point)
        assert updated_default.spec.calibration.label == "1:50"
        assert updated_custom.spec.calibration.mm_per_point == pytest.approx(
            custom_cal.mm_per_point
        )

        result = session.save_copy(out_path, flatten=False)
        assert result.metrics["measurements_applied"] == 2
        assert result.metrics["flattened"] is False
    finally:
        session.close()

    # Reopen saved copy and verify scale token persisted in metadata
    reopened = DocumentSession()
    try:
        reopened.open(out_path)
        assert reopened.default_calibration.label == "1:50"
        assert reopened.default_calibration.mm_per_point == pytest.approx(new_cal.mm_per_point)
    finally:
        reopened.close()


def test_save_copy_non_destructive_unflattened_and_flattened(tmp_path: Path) -> None:
    pdf_path = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)
    original_bytes = pdf_path.read_bytes()
    out_annot = tmp_path / "out_annot.pdf"
    out_flat = tmp_path / "out_flat.pdf"

    session = DocumentSession()
    try:
        session.open(pdf_path)
        uid0 = session.page_uid_at(0)
        uid2 = session.page_uid_at(2)

        # Refuse overwriting source file
        with pytest.raises(UnsafeOverwriteError):
            session.save_copy(pdf_path, allow_overwrite=True)

        # Edit pages: move page 2 up, rotate page 0, delete page 1
        session.rotate_page(0, 90)
        session.delete_page(1)  # pages now: [uid0, uid2]
        session.move_page(1, -1)  # pages now: [uid2, uid0]

        session.add_measurement(uid0, _distance_spec(page_number=1))
        session.add_stamp(uid2, _stamp_spec(page_number=3))

        res_annot = session.save_copy(out_annot, flatten=False)
        assert res_annot.metrics["pages_output"] == 2
        assert res_annot.metrics["page_edits_applied"] is True
        assert res_annot.metrics["measurements_applied"] == 1
        assert res_annot.metrics["stamps_applied"] == 1
        assert res_annot.metrics["flattened"] is False

        res_flat = session.save_copy(out_flat, flatten=True)
        assert res_flat.metrics["pages_output"] == 2
        assert res_flat.metrics["flattened"] is True
    finally:
        session.close()

    # Original file bytes must remain strictly untouched
    assert pdf_path.read_bytes() == original_bytes

    # Unflattened output has annotations on the mapped display pages
    with pymupdf.open(out_annot) as doc_annot:
        assert doc_annot.page_count == 2
        assert doc_annot[1].rotation == 90
        p0_annots = list(doc_annot[0].annots() or [])
        p1_annots = list(doc_annot[1].annots() or [])
        assert len(p0_annots) == 1  # stamp on uid2 (now page 1)
        assert len(p1_annots) == 2  # line + freetext label on uid0 (now page 2)

    # Flattened output has zero remaining annotations
    with pymupdf.open(out_flat) as doc_flat:
        assert doc_flat.page_count == 2
        assert sum(len(list(p.annots() or [])) for p in doc_flat) == 0


def test_overlay_crud_and_clear(tmp_path: Path) -> None:
    pdf_path = create_multipage_pdf(tmp_path / "crud.pdf", num_pages=1)
    session = DocumentSession()
    try:
        session.open(pdf_path)
        uid0 = session.page_uid_at(0)

        m = session.add_measurement(uid0, _distance_spec())
        s = session.add_stamp(uid0, _stamp_spec())
        assert len(session.all_measurements()) == 1
        assert len(session.all_stamps()) == 1

        new_m_spec = _distance_spec(calibration=ScaleCalibration.from_ratio(10.0))
        session.update_measurement(m.uid, new_m_spec, uses_default_scale=False)
        got_m = session.get_measurement(m.uid)
        assert got_m is not None
        assert got_m.uses_default_scale is False
        assert got_m.spec == new_m_spec

        new_s_spec = _stamp_spec()
        session.update_stamp(s.uid, new_s_spec)
        assert session.get_stamp(s.uid) is not None

        assert session.remove_measurement(m.uid) is True
        assert session.remove_measurement(m.uid) is False
        assert session.remove_stamp(s.uid) is True
        assert session.remove_stamp(s.uid) is False

        session.add_measurement(uid0, _distance_spec())
        session.add_stamp(uid0, _stamp_spec())
        session.clear_overlays()
        assert session.all_measurements() == []
        assert session.all_stamps() == []

        session.set_unit(MeasureUnit.CM)
        assert session.unit is MeasureUnit.CM
    finally:
        session.close()
