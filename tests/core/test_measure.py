"""Unit and round-trip integration tests for pedro_editor.core.measure."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pymupdf
import pytest

from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidInputError,
    InvalidPageRangeError,
    OutputExistsError,
    PdfNotFoundError,
    UnsafeOverwriteError,
)
from pedro_editor.core.flatten import FlattenConfig, FlattenMode, flatten_pdf
from pedro_editor.core.measure import (
    MM_PER_INCH,
    MM_PER_PDF_POINT,
    PDF_POINTS_PER_INCH,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
    apply_measurements,
    compute_distance,
    compute_polygon_area,
    compute_polyline_length,
    evaluate_measurement,
)
from pedro_editor.core.models import OperationStatus
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
)


def _render_page_rgb(pdf_path: Path, page_index: int = 0, dpi: int = 96) -> np.ndarray:
    """Render a PDF page to an HxWx3 uint8 numpy array."""
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
        return arr.copy()


class TestCalibration:
    def test_ratio_calibration_labels_and_values(self) -> None:
        c1 = ScaleCalibration.from_ratio(1)
        assert c1.label == "1:1"
        assert c1.scale_ratio == pytest.approx(1.0)
        assert c1.mm_per_point == pytest.approx(MM_PER_INCH / PDF_POINTS_PER_INCH)

        c50 = ScaleCalibration.from_ratio(50)
        assert c50.label == "1:50"
        assert c50.scale_ratio == pytest.approx(50.0)
        assert c50.mm_per_point == pytest.approx(MM_PER_PDF_POINT * 50.0)

        c100 = ScaleCalibration.from_ratio(100.0)
        assert c100.label == "1:100"
        assert c100.scale_ratio == pytest.approx(100.0)
        assert c100.mm_per_point == pytest.approx(MM_PER_PDF_POINT * 100.0)

        c_frac = ScaleCalibration.from_ratio(12.5)
        assert c_frac.label == "1:12.5"
        assert c_frac.scale_ratio == pytest.approx(12.5)

    def test_reference_segment_calibration_units(self) -> None:
        # 1 inch = 72 pt = 25.4 mm at 1:1. If 72 pt represents 2.54 m (2540 mm),
        # effective ratio must be 1:100.
        cal_m = ScaleCalibration.from_reference_segment(
            Point2D(0, 0),
            Point2D(72, 0),
            real_length=2.54,
            unit=MeasureUnit.M,
        )
        assert cal_m.scale_ratio == pytest.approx(100.0)
        assert cal_m.mm_per_point == pytest.approx(2540.0 / 72.0)

        cal_cm = ScaleCalibration.from_reference_segment(
            Point2D(0, 0),
            Point2D(72, 0),
            real_length=254.0,
            unit=MeasureUnit.CM,
        )
        assert cal_cm.mm_per_point == pytest.approx(cal_m.mm_per_point)

        cal_mm = ScaleCalibration.from_reference_segment(
            Point2D(0, 0),
            Point2D(72, 0),
            real_length=2540.0,
            unit=MeasureUnit.MM,
        )
        assert cal_mm.mm_per_point == pytest.approx(cal_m.mm_per_point)

    @pytest.mark.parametrize("bad_value", [0, -10, float("nan"), float("inf"), True, False])
    def test_invalid_ratio_rejected(self, bad_value: object) -> None:
        with pytest.raises(InvalidInputError):
            ScaleCalibration.from_ratio(bad_value)  # type: ignore[arg-type]

    def test_zero_length_reference_segment_rejected(self) -> None:
        with pytest.raises(InvalidInputError):
            ScaleCalibration.from_reference_segment(
                Point2D(10, 20),
                Point2D(10, 20),
                real_length=5.0,
            )

    @pytest.mark.parametrize("bad_length", [0, -2.5, float("nan"), float("inf"), True])
    def test_invalid_reference_real_length_rejected(self, bad_length: object) -> None:
        with pytest.raises(InvalidInputError):
            ScaleCalibration.from_reference_segment(
                Point2D(0, 0),
                Point2D(100, 0),
                real_length=bad_length,  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize("bad_coord", [float("nan"), float("inf"), float("-inf"), True, "1"])
    def test_invalid_point_coordinates_rejected(self, bad_coord: object) -> None:
        with pytest.raises(InvalidInputError):
            Point2D(bad_coord, 0.0)  # type: ignore[arg-type]


class TestGeometryMath:
    def test_distance_unit_conversions(self) -> None:
        # Use clean calibration: 1 pt = 100 mm = 10 cm = 0.1 m
        cal = ScaleCalibration(mm_per_point=100.0, label="Custom")
        p1, p2 = Point2D(10, 20), Point2D(40, 60)  # 3-4-5 triangle -> 50 pt -> 5000 mm

        d_mm = compute_distance(p1, p2, cal, MeasureUnit.MM)
        d_cm = compute_distance(p1, p2, cal, MeasureUnit.CM)
        d_m = compute_distance(p1, p2, cal, MeasureUnit.M)

        assert d_mm.value_mm == pytest.approx(5000.0)
        assert d_mm.value_in_unit == pytest.approx(5000.0)
        assert d_mm.unit_suffix == "mm"
        assert d_mm.formatted == "5000.00 mm"

        assert d_cm.value_in_unit == pytest.approx(500.0)
        assert d_cm.unit_suffix == "cm"
        assert d_cm.formatted == "500.00 cm"

        assert d_m.value_in_unit == pytest.approx(5.0)
        assert d_m.unit_suffix == "m"
        assert d_m.formatted == "5.00 m"
        assert d_m.perimeter_in_unit is None

    def test_polyline_length(self) -> None:
        cal = ScaleCalibration(mm_per_point=10.0, label="10mm/pt")
        pts = [Point2D(0, 0), Point2D(30, 0), Point2D(30, 40), Point2D(0, 0)]
        val = compute_polyline_length(pts, cal, MeasureUnit.M)
        # 30 + 40 + 50 = 120 pt -> 1200 mm -> 1.20 m
        assert val.kind is MeasurementKind.POLYLINE
        assert val.value_mm == pytest.approx(1200.0)
        assert val.value_in_unit == pytest.approx(1.2)
        assert val.formatted == "1.20 m"

    def test_polygon_area_rectangle_triangle_and_l_shape(self) -> None:
        # 1 pt = 1000 mm = 1 m for crystal-clear geometry checks.
        cal = ScaleCalibration(mm_per_point=1000.0, label="1m/pt")

        # 1) Axis-aligned rectangle: 4 x 3 m -> area 12 m², perimeter 14 m
        rect = [Point2D(0, 0), Point2D(4, 0), Point2D(4, 3), Point2D(0, 3)]
        rect_val = compute_polygon_area(rect, cal, MeasureUnit.M)
        assert rect_val.value_in_unit == pytest.approx(12.0)
        assert rect_val.perimeter_in_unit == pytest.approx(14.0)
        assert rect_val.unit_suffix == "m²"
        assert rect_val.formatted == "12.00 m²"

        # Verify cm² and mm² conversion consistency
        rect_cm = compute_polygon_area(rect, cal, MeasureUnit.CM)
        rect_mm = compute_polygon_area(rect, cal, MeasureUnit.MM)
        assert rect_cm.value_in_unit == pytest.approx(120_000.0)
        assert rect_cm.unit_suffix == "cm²"
        assert rect_mm.value_in_unit == pytest.approx(12_000_000.0)
        assert rect_mm.unit_suffix == "mm²"

        # 2) Right triangle: base 6, height 8 -> area 24 m², perimeter 24 m
        tri = [Point2D(0, 0), Point2D(6, 0), Point2D(0, 8)]
        tri_val = compute_polygon_area(tri, cal, MeasureUnit.M)
        assert tri_val.value_in_unit == pytest.approx(24.0)
        assert tri_val.perimeter_in_unit == pytest.approx(24.0)

        # 3) L-shape (concave polygon): 4x4 outer minus 2x2 notch -> area 12 m², perimeter 16 m
        l_shape = [
            Point2D(0, 0),
            Point2D(4, 0),
            Point2D(4, 2),
            Point2D(2, 2),
            Point2D(2, 4),
            Point2D(0, 4),
        ]
        l_val = compute_polygon_area(l_shape, cal, MeasureUnit.M)
        assert l_val.value_in_unit == pytest.approx(12.0)
        assert l_val.perimeter_in_unit == pytest.approx(16.0)

        # Reversing winding order must give identical positive area
        l_rev = compute_polygon_area(list(reversed(l_shape)), cal, MeasureUnit.M)
        assert l_rev.value_in_unit == pytest.approx(12.0)
        assert l_rev.perimeter_in_unit == pytest.approx(16.0)

    def test_evaluate_measurement_matches_direct_functions(self) -> None:
        cal = ScaleCalibration.from_ratio(50)
        spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(0, 0), Point2D(72, 0)),
            unit=MeasureUnit.CM,
            calibration=cal,
        )
        evaluated = evaluate_measurement(spec)
        direct = compute_distance(Point2D(0, 0), Point2D(72, 0), cal, MeasureUnit.CM)
        assert evaluated == direct
        # 1 inch at 1:50 = 2.54 * 50 cm = 127 cm
        assert evaluated.value_in_unit == pytest.approx(2.54 * 50.0)


class TestSpecValidation:
    def test_wrong_point_counts(self) -> None:
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(0, 0), Point2D(10, 0), Point2D(20, 0)),
            )
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(0, 0),),
            )
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.AREA,
                points=(Point2D(0, 0), Point2D(10, 0)),
            )

    @pytest.mark.parametrize("bad_page", [0, -1, True, False, 1.5])
    def test_invalid_page_number(self, bad_page: object) -> None:
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=bad_page,  # type: ignore[arg-type]
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(0, 0), Point2D(10, 0)),
            )

    @pytest.mark.parametrize(
        "bad_color",
        [
            (0.1, 0.2),
            (0.1, 0.2, 0.3, 0.4),
            (-0.1, 0.5, 0.5),
            (0.5, 1.2, 0.5),
            (True, 0.5, 0.5),
        ],
    )
    def test_invalid_color(self, bad_color: tuple[float, ...]) -> None:
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(0, 0), Point2D(10, 0)),
                color=bad_color,  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize("bad_width", [0, -1.0, float("nan"), True])
    def test_invalid_line_width(self, bad_width: object) -> None:
        with pytest.raises(InvalidInputError):
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(0, 0), Point2D(10, 0)),
                line_width=bad_width,  # type: ignore[arg-type]
            )


class TestApplyMeasurements:
    def test_round_trip_persistence_and_vector_flatten(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=2)
        measured = tmp_path / "measured.pdf"
        flattened = tmp_path / "flattened.pdf"

        cal = ScaleCalibration.from_ratio(50)
        specs = [
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80, 220), Point2D(380, 220)),
                unit=MeasureUnit.M,
                calibration=cal,
            ),
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.POLYLINE,
                points=(Point2D(80, 320), Point2D(200, 320), Point2D(200, 420)),
                unit=MeasureUnit.M,
                calibration=cal,
                color=(0.1, 0.4, 0.8),
            ),
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.AREA,
                points=(
                    Point2D(100, 500),
                    Point2D(320, 500),
                    Point2D(320, 650),
                    Point2D(100, 650),
                ),
                unit=MeasureUnit.M,
                calibration=cal,
                color=(0.1, 0.6, 0.2),
            ),
            MeasurementSpec(
                page_number=2,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(60, 200), Point2D(260, 200)),
                unit=MeasureUnit.CM,
                calibration=cal,
                label_override="Custom Span",
            ),
        ]

        result = apply_measurements(src, measured, specs)
        assert result.status is OperationStatus.SUCCESS
        assert result.operation == "apply_measurements"
        assert result.metrics["measurements_applied"] == 4
        assert result.metrics["annotations_added"] == 8  # 1 geometry + 1 freetext per measurement
        assert result.metrics["pages_modified"] == 2
        assert measured.exists()

        # Verify PDF annotations actually exist and include expected content.
        with pymupdf.open(measured) as doc:
            p1_annots = list(doc[0].annots() or [])
            p2_annots = list(doc[1].annots() or [])
            assert len(p1_annots) == 6
            assert len(p2_annots) == 2

            p1_contents = [a.info.get("content", "") for a in p1_annots]
            assert any("m²" in c for c in p1_contents)
            assert any(a.info.get("content") == "Custom Span" for a in p2_annots)

        # Flatten with VECTOR mode and verify annotations are gone while pixels remain visible.
        flat_res = flatten_pdf(
            measured,
            flattened,
            FlattenConfig(mode=FlattenMode.VECTOR),
        )
        assert flat_res.metrics["annotations_before"] == 8
        assert flat_res.metrics["annotations_after"] == 0

        orig_rgb = _render_page_rgb(src, page_index=0)
        flat_rgb = _render_page_rgb(flattened, page_index=0)
        assert orig_rgb.shape == flat_rgb.shape
        diff_pixels = int(np.count_nonzero(np.any(orig_rgb != flat_rgb, axis=2)))
        assert diff_pixels > 500

    def test_empty_measurements_raises(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=1)
        out = tmp_path / "out.pdf"
        with pytest.raises(InvalidInputError):
            apply_measurements(src, out, [])

    def test_out_of_range_page_raises(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=2)
        out = tmp_path / "out.pdf"
        spec = MeasurementSpec(
            page_number=3,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(10, 10), Point2D(50, 10)),
        )
        with pytest.raises(InvalidPageRangeError):
            apply_measurements(src, out, [spec])

    def test_overwrite_protection(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=1)
        existing = create_multipage_pdf(tmp_path / "existing.pdf", num_pages=1)
        spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(10, 10), Point2D(50, 10)),
        )

        with pytest.raises(UnsafeOverwriteError):
            apply_measurements(src, src, [spec], allow_overwrite=True)

        with pytest.raises(OutputExistsError):
            apply_measurements(src, existing, [spec], allow_overwrite=False)

        res = apply_measurements(src, existing, [spec], allow_overwrite=True)
        assert res.status is OperationStatus.SUCCESS

    def test_missing_encrypted_and_corrupted_pdfs(self, tmp_path: Path) -> None:
        spec = MeasurementSpec(
            page_number=1,
            kind=MeasurementKind.DISTANCE,
            points=(Point2D(10, 10), Point2D(50, 10)),
        )

        with pytest.raises(PdfNotFoundError):
            apply_measurements(tmp_path / "missing.pdf", tmp_path / "out1.pdf", [spec])

        corrupted = create_corrupted_pdf(tmp_path / "bad.pdf")
        with pytest.raises(CorruptedPdfError):
            apply_measurements(corrupted, tmp_path / "out2.pdf", [spec])

        encrypted = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw1")
        with pytest.raises(EncryptedPdfError):
            apply_measurements(encrypted, tmp_path / "out3.pdf", [spec])

        with pytest.raises(EncryptedPdfError):
            apply_measurements(encrypted, tmp_path / "out4.pdf", [spec], password="wrong")

        res = apply_measurements(encrypted, tmp_path / "out5.pdf", [spec], password="pw1")
        assert math.isclose(float(res.metrics["annotations_added"]), 2.0)


def test_resize_measurement_to_length_and_line_styles(tmp_path: Path) -> None:
    from pedro_editor.core import LineStyle, resize_measurement_to_length

    cal = ScaleCalibration.from_ratio(100.0)
    dist = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.DISTANCE,
        points=(Point2D(10.0, 20.0), Point2D(110.0, 20.0)),
        unit=MeasureUnit.M,
        calibration=cal,
        line_style=LineStyle.DASHED,
        opacity=0.65,
        comment="Wall A",
    )
    resized_dist = resize_measurement_to_length(dist, 25.0)
    assert evaluate_measurement(resized_dist).value_in_unit == pytest.approx(25.0, abs=1e-3)
    assert resized_dist.points[0] == Point2D(10.0, 20.0)
    assert resized_dist.points[1].y == pytest.approx(20.0, abs=1e-5)

    poly = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.POLYLINE,
        points=(Point2D(0.0, 0.0), Point2D(50.0, 0.0), Point2D(50.0, 50.0)),
        unit=MeasureUnit.M,
        calibration=cal,
        line_style=LineStyle.DOTTED,
    )
    resized_poly = resize_measurement_to_length(poly, 12.0)
    assert evaluate_measurement(resized_poly).value_in_unit == pytest.approx(12.0, abs=1e-3)

    area = MeasurementSpec(
        page_number=1,
        kind=MeasurementKind.AREA,
        points=(Point2D(0.0, 0.0), Point2D(50.0, 0.0), Point2D(50.0, 50.0)),
        unit=MeasureUnit.M,
        calibration=cal,
    )
    with pytest.raises(InvalidInputError):
        resize_measurement_to_length(area, 10.0)

    src = create_multipage_pdf(tmp_path / "styles.pdf", num_pages=1)
    out = tmp_path / "styles_out.pdf"
    res = apply_measurements(src, out, [resized_dist, resized_poly])
    assert res.status is OperationStatus.SUCCESS
    with pymupdf.open(out) as doc:
        annots = list(doc[0].annots() or [])
        assert any("Wall A" in (a.info.get("content") or "") for a in annots)
