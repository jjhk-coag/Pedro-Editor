"""Tests for page extraction, deletion, and noise-tolerant blank-page detection."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EmptyPdfError,
    EncryptedPdfError,
    InvalidInputError,
    InvalidPageRangeError,
    OutputExistsError,
    PdfNotFoundError,
    UnsafeOverwriteError,
)
from pedro_editor.core.models import OperationStatus
from pedro_editor.core.pages import (
    BlankDetectionConfig,
    delete_pages,
    detect_blank_pages,
    extract_pages,
    remove_blank_pages,
)
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
    create_noisy_blank_scan_pdf,
)


def _page_texts(pdf_path: Path) -> list[str]:
    with pymupdf.open(pdf_path) as doc:
        return [page.get_text("text").strip() for page in doc]


class TestBlankDetectionConfig:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"white_threshold": 99},
            {"white_threshold": 255},
            {"white_threshold": True},
            {"max_ink_ratio": -0.01},
            {"max_ink_ratio": 0.51},
            {"margin_ratio": -0.01},
            {"margin_ratio": 0.25},
            {"render_dpi": 35},
            {"render_dpi": 301},
        ],
    )
    def test_invalid_config_raises(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(InvalidInputError):
            BlankDetectionConfig(**kwargs)  # type: ignore[arg-type]

    def test_boundary_values_valid(self) -> None:
        cfg = BlankDetectionConfig(
            white_threshold=100,
            max_ink_ratio=0.0,
            margin_ratio=0.0,
            render_dpi=36,
        )
        assert cfg.white_threshold == 100
        cfg_high = BlankDetectionConfig(
            white_threshold=254,
            max_ink_ratio=0.5,
            margin_ratio=0.249,
            render_dpi=300,
        )
        assert cfg_high.render_dpi == 300


class TestExtractPages:
    def test_extract_single_page(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=5)
        out = tmp_path / "out.pdf"

        result = extract_pages(src, out, "3")

        assert result.operation == "extract_pages"
        assert result.status == OperationStatus.SUCCESS
        assert result.metrics["source_pages"] == 5
        assert result.metrics["extracted_pages"] == 1
        assert result.metrics["output_bytes"] == out.stat().st_size
        assert _page_texts(out) == ["Pedro-Editor Synthetic Page 3 of 5"]

    def test_extract_range(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=6)
        out = tmp_path / "out.pdf"

        result = extract_pages(src, out, "2-4")

        assert result.metrics["extracted_pages"] == 3
        assert _page_texts(out) == [
            "Pedro-Editor Synthetic Page 2 of 6",
            "Pedro-Editor Synthetic Page 3 of 6",
            "Pedro-Editor Synthetic Page 4 of 6",
        ]

    def test_extract_combined_preserves_order_and_deduplicates(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=6)
        out = tmp_path / "out.pdf"

        result = extract_pages(src, out, "5, 1-2, 4, 2")

        assert result.metrics["extracted_pages"] == 4
        assert _page_texts(out) == [
            "Pedro-Editor Synthetic Page 1 of 6",
            "Pedro-Editor Synthetic Page 2 of 6",
            "Pedro-Editor Synthetic Page 4 of 6",
            "Pedro-Editor Synthetic Page 5 of 6",
        ]

    @pytest.mark.parametrize("bad_spec", ["", "0", "7", "4-2", "1-a", "1,,2"])
    def test_extract_invalid_range_raises(self, tmp_path: Path, bad_spec: str) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=5)
        out = tmp_path / "out.pdf"

        with pytest.raises(InvalidPageRangeError):
            extract_pages(src, out, bad_spec)
        assert not out.exists()

    def test_extract_refuses_overwrite_input(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=3)

        with pytest.raises(UnsafeOverwriteError):
            extract_pages(src, src, "1", allow_overwrite=True)

    def test_extract_refuses_existing_output_unless_allowed(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=3)
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")

        with pytest.raises(OutputExistsError):
            extract_pages(src, out, "1")

        result = extract_pages(src, out, "2", allow_overwrite=True)
        assert result.metrics["extracted_pages"] == 1
        assert _page_texts(out) == ["Pedro-Editor Synthetic Page 2 of 3"]

    def test_extract_encrypted_pdf(self, tmp_path: Path) -> None:
        src = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw")
        out = tmp_path / "out.pdf"

        with pytest.raises(EncryptedPdfError):
            extract_pages(src, out, "1")
        with pytest.raises(EncryptedPdfError):
            extract_pages(src, out, "1", password="wrong")

        result = extract_pages(src, out, "2", password="pw")
        assert result.metrics["extracted_pages"] == 1
        assert _page_texts(out) == ["Confidential page 2"]


class TestDeletePages:
    def test_delete_subset_preserves_exact_remaining_texts(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=5)
        out = tmp_path / "out.pdf"

        result = delete_pages(src, out, "2, 4-5")

        assert result.operation == "delete_pages"
        assert result.status == OperationStatus.SUCCESS
        assert result.metrics["source_pages"] == 5
        assert result.metrics["deleted_pages"] == 3
        assert result.metrics["remaining_pages"] == 2
        assert result.metrics["output_bytes"] == out.stat().st_size
        assert _page_texts(out) == [
            "Pedro-Editor Synthetic Page 1 of 5",
            "Pedro-Editor Synthetic Page 3 of 5",
        ]

    def test_delete_all_pages_raises_empty_pdf_error(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=4)
        out = tmp_path / "out.pdf"

        with pytest.raises(EmptyPdfError):
            delete_pages(src, out, "1-4")
        assert not out.exists()

    def test_delete_refuses_overwrite_input(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=3)

        with pytest.raises(UnsafeOverwriteError):
            delete_pages(src, src, "1", allow_overwrite=True)

    def test_delete_encrypted_pdf(self, tmp_path: Path) -> None:
        src = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw")
        out = tmp_path / "out.pdf"

        with pytest.raises(EncryptedPdfError):
            delete_pages(src, out, "1")

        result = delete_pages(src, out, "1", password="pw")
        assert result.metrics["remaining_pages"] == 1
        assert _page_texts(out) == ["Confidential page 2"]


class TestBlankPageDetectionAndRemoval:
    def test_detect_noisy_blank_scan_pdf(self, tmp_path: Path) -> None:
        src = create_noisy_blank_scan_pdf(tmp_path / "noisy.pdf")

        infos = detect_blank_pages(src)

        assert len(infos) == 4
        assert [info.page_number for info in infos] == [1, 2, 3, 4]
        assert [info.page_index for info in infos] == [0, 1, 2, 3]
        assert infos[0].is_blank is False  # normal drawing
        assert infos[1].is_blank is True  # pure white blank
        assert infos[2].is_blank is True  # noisy blank scan with edge shadow + dust
        assert infos[3].is_blank is False  # blank background with sticky-note annotation

    def test_remove_blank_pages_keeps_content_and_annotation(self, tmp_path: Path) -> None:
        src = create_noisy_blank_scan_pdf(tmp_path / "noisy.pdf")
        out = tmp_path / "cleaned.pdf"

        result = remove_blank_pages(src, out)

        assert result.operation == "remove_blank_pages"
        assert result.status == OperationStatus.SUCCESS
        assert result.warnings == ()
        assert result.metrics["source_pages"] == 4
        assert result.metrics["blank_pages_removed"] == 2
        assert result.metrics["remaining_pages"] == 2
        assert result.metrics["removed_page_numbers"] == "2,3"
        assert result.metrics["output_bytes"] == out.stat().st_size

        with pymupdf.open(out) as doc:
            assert doc.page_count == 2
            # Page 2 in output must still carry the sticky-note annotation from original page 4
            annots = list(doc[1].annots() or [])
            assert len(annots) == 1

    def test_remove_blank_pages_all_blank_raises(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(
            tmp_path / "all_blank.pdf",
            num_pages=3,
            blank_page_indices=(0, 1, 2),
        )
        out = tmp_path / "cleaned.pdf"

        with pytest.raises(EmptyPdfError):
            remove_blank_pages(src, out)
        assert not out.exists()

    def test_remove_blank_pages_no_blanks_warns_and_preserves_all(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "no_blanks.pdf", num_pages=3)
        out = tmp_path / "cleaned.pdf"

        result = remove_blank_pages(src, out)

        assert result.status == OperationStatus.WARNING
        assert len(result.warnings) >= 1
        assert result.metrics["source_pages"] == 3
        assert result.metrics["blank_pages_removed"] == 0
        assert result.metrics["remaining_pages"] == 3
        assert result.metrics["removed_page_numbers"] == ""
        assert _page_texts(out) == _page_texts(src)

    def test_detect_and_remove_missing_or_corrupted_pdf(self, tmp_path: Path) -> None:
        missing = tmp_path / "does_not_exist.pdf"
        corrupt = create_corrupted_pdf(tmp_path / "corrupt.pdf")
        out = tmp_path / "out.pdf"

        with pytest.raises(PdfNotFoundError):
            detect_blank_pages(missing)
        with pytest.raises(CorruptedPdfError):
            detect_blank_pages(corrupt)
        with pytest.raises(PdfNotFoundError):
            extract_pages(missing, out, "1")
        with pytest.raises(CorruptedPdfError):
            delete_pages(corrupt, out, "1")

    def test_detect_blank_pages_encrypted(self, tmp_path: Path) -> None:
        src = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw")

        with pytest.raises(EncryptedPdfError):
            detect_blank_pages(src)

        infos = detect_blank_pages(src, BlankDetectionConfig(password="pw"))
        assert len(infos) == 2
        assert all(info.ink_ratio > 0.0 for info in infos)
