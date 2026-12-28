"""Tests for page rotation and reordering operations."""

from __future__ import annotations

from pathlib import Path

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
from pedro_editor.core.models import OperationStatus
from pedro_editor.core.organize import VALID_ROTATION_ANGLES, reorder_pages, rotate_pages
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
)


class TestRotatePages:
    def test_valid_rotation_angles_constant(self) -> None:
        assert frozenset({90, 180, 270}) == VALID_ROTATION_ANGLES

    @pytest.mark.parametrize("angle", [90, 180, 270])
    def test_rotate_all_pages(self, tmp_path: Path, angle: int) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)
        out = tmp_path / f"rotated_{angle}.pdf"

        result = rotate_pages(src, out, angle)

        assert result.operation == "rotate_pages"
        assert result.status == OperationStatus.SUCCESS
        assert result.input_paths == (src.resolve(),)
        assert result.output_paths == (out.resolve(),)
        assert result.metrics["source_pages"] == 3
        assert result.metrics["pages_rotated"] == 3
        assert result.metrics["angle"] == angle
        assert result.metrics["output_bytes"] == out.stat().st_size
        assert result.metrics["output_bytes"] > 0

        with pymupdf.open(out) as doc:
            assert [page.rotation for page in doc] == [angle, angle, angle]

        # Input remains untouched at 0 degrees
        with pymupdf.open(src) as doc:
            assert [page.rotation for page in doc] == [0, 0, 0]

    def test_rotate_subset_leaves_other_pages_unchanged(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=4)
        out = tmp_path / "subset.pdf"

        result = rotate_pages(src, out, 90, pages="1,3")

        assert result.metrics["source_pages"] == 4
        assert result.metrics["pages_rotated"] == 2
        assert result.metrics["angle"] == 90

        with pymupdf.open(out) as doc:
            assert [page.rotation for page in doc] == [90, 0, 90, 0]

    def test_cumulative_rotation_wraps_to_zero(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=2)
        step1 = tmp_path / "step1.pdf"
        step2 = tmp_path / "step2.pdf"

        rotate_pages(src, step1, 90)
        rotate_pages(step1, step2, 270)

        with pymupdf.open(step2) as doc:
            assert [page.rotation for page in doc] == [0, 0]

    @pytest.mark.parametrize("angle", [0, 45, -90, 360, True, False, "90"])
    def test_invalid_angles_raise_invalid_input(self, tmp_path: Path, angle: object) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=2)
        out = tmp_path / "out.pdf"

        with pytest.raises(InvalidInputError):
            rotate_pages(src, out, angle)  # type: ignore[arg-type]

        assert not out.exists()

    def test_refuses_overwrite_input(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=2)

        with pytest.raises(UnsafeOverwriteError):
            rotate_pages(src, src, 90, allow_overwrite=True)

    def test_refuses_existing_output_without_flag(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=2)
        out = tmp_path / "existing.pdf"
        out.write_bytes(b"placeholder")

        with pytest.raises(OutputExistsError):
            rotate_pages(src, out, 90)

        assert out.read_bytes() == b"placeholder"

    def test_allows_overwrite_existing_output(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=2)
        out = tmp_path / "existing.pdf"
        out.write_bytes(b"placeholder")

        result = rotate_pages(src, out, 180, allow_overwrite=True)
        assert result.status == OperationStatus.SUCCESS

        with pymupdf.open(out) as doc:
            assert [page.rotation for page in doc] == [180, 180]

    def test_encrypted_pdf_requires_valid_password(self, tmp_path: Path) -> None:
        src = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw")
        out = tmp_path / "out.pdf"

        with pytest.raises(EncryptedPdfError):
            rotate_pages(src, out, 90)

        with pytest.raises(EncryptedPdfError):
            rotate_pages(src, out, 90, password="wrong")

        result = rotate_pages(src, out, 90, password="pw")
        assert result.metrics["pages_rotated"] == 2
        with pymupdf.open(out) as doc:
            assert [page.rotation for page in doc] == [90, 90]

    def test_corrupted_pdf_raises(self, tmp_path: Path) -> None:
        src = create_corrupted_pdf(tmp_path / "bad.pdf")
        out = tmp_path / "out.pdf"

        with pytest.raises(CorruptedPdfError):
            rotate_pages(src, out, 90)

        assert not out.exists()

    def test_missing_pdf_raises(self, tmp_path: Path) -> None:
        src = tmp_path / "missing.pdf"
        out = tmp_path / "out.pdf"

        with pytest.raises(PdfNotFoundError):
            rotate_pages(src, out, 90)

        assert not out.exists()


class TestReorderPages:
    def test_reverse_order(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=4)
        out = tmp_path / "reversed.pdf"

        result = reorder_pages(src, out, [4, 3, 2, 1])

        assert result.operation == "reorder_pages"
        assert result.status == OperationStatus.SUCCESS
        assert result.input_paths == (src.resolve(),)
        assert result.output_paths == (out.resolve(),)
        assert result.metrics["total_pages"] == 4
        assert result.metrics["order"] == "4,3,2,1"
        assert result.metrics["output_bytes"] == out.stat().st_size
        assert result.metrics["output_bytes"] > 0

        with pymupdf.open(out) as doc:
            texts = [page.get_text().strip() for page in doc]
        assert texts == [
            "Pedro-Editor Synthetic Page 4 of 4",
            "Pedro-Editor Synthetic Page 3 of 4",
            "Pedro-Editor Synthetic Page 2 of 4",
            "Pedro-Editor Synthetic Page 1 of 4",
        ]

    def test_custom_permutation(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)
        out = tmp_path / "custom.pdf"

        result = reorder_pages(src, out, [3, 1, 2])

        assert result.metrics["total_pages"] == 3
        assert result.metrics["order"] == "3,1,2"

        with pymupdf.open(out) as doc:
            texts = [page.get_text().strip() for page in doc]
        assert texts == [
            "Pedro-Editor Synthetic Page 3 of 3",
            "Pedro-Editor Synthetic Page 1 of 3",
            "Pedro-Editor Synthetic Page 2 of 3",
        ]

        # Input remains in original order
        with pymupdf.open(src) as doc:
            src_texts = [page.get_text().strip() for page in doc]
        assert src_texts == [
            "Pedro-Editor Synthetic Page 1 of 3",
            "Pedro-Editor Synthetic Page 2 of 3",
            "Pedro-Editor Synthetic Page 3 of 3",
        ]

    @pytest.mark.parametrize(
        "bad_order",
        [
            [],  # empty
            [1, 1, 2],  # duplicate
            [1, 2],  # missing page / wrong length
            [1, 2, 3, 4],  # too long / out of bounds
            [0, 1, 2],  # out of bounds (zero)
            [1, -2, 3],  # out of bounds (negative)
            [True, 2, 3],  # boolean
            [1, False, 3],  # boolean
            ["1", 2, 3],  # non-int
        ],
    )
    def test_invalid_order_raises_invalid_page_range(
        self, tmp_path: Path, bad_order: list[object]
    ) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)
        out = tmp_path / "out.pdf"

        with pytest.raises(InvalidPageRangeError):
            reorder_pages(src, out, bad_order)  # type: ignore[arg-type]

        assert not out.exists()

    def test_refuses_overwrite_input(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)

        with pytest.raises(UnsafeOverwriteError):
            reorder_pages(src, src, [3, 2, 1], allow_overwrite=True)

    def test_refuses_existing_output_without_flag(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)
        out = tmp_path / "existing.pdf"
        out.write_bytes(b"placeholder")

        with pytest.raises(OutputExistsError):
            reorder_pages(src, out, [3, 2, 1])

        assert out.read_bytes() == b"placeholder"

    def test_encrypted_pdf_requires_valid_password(self, tmp_path: Path) -> None:
        src = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw")
        out = tmp_path / "out.pdf"

        with pytest.raises(EncryptedPdfError):
            reorder_pages(src, out, [2, 1])

        with pytest.raises(EncryptedPdfError):
            reorder_pages(src, out, [2, 1], password="wrong")

        result = reorder_pages(src, out, [2, 1], password="pw")
        assert result.metrics["order"] == "2,1"
        with pymupdf.open(out) as doc:
            assert [page.get_text().strip() for page in doc] == [
                "Confidential page 2",
                "Confidential page 1",
            ]

    def test_corrupted_pdf_raises(self, tmp_path: Path) -> None:
        src = create_corrupted_pdf(tmp_path / "bad.pdf")
        out = tmp_path / "out.pdf"

        with pytest.raises(CorruptedPdfError):
            reorder_pages(src, out, [1])

        assert not out.exists()

    def test_missing_pdf_raises(self, tmp_path: Path) -> None:
        src = tmp_path / "missing.pdf"
        out = tmp_path / "out.pdf"

        with pytest.raises(PdfNotFoundError):
            reorder_pages(src, out, [1])

        assert not out.exists()
