"""Tests for pedro_editor.core.split_merge."""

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
from pedro_editor.core.split_merge import (
    SplitConfig,
    SplitMode,
    merge_pdfs,
    split_pdf,
)
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
)


def _page_texts(pdf_path: Path, *, password: str | None = None) -> list[str]:
    """Read extracted text for each page in a PDF."""
    with pymupdf.open(pdf_path) as doc:
        if doc.needs_pass and password is not None:
            assert doc.authenticate(password)
        return [page.get_text("text").strip() for page in doc]


class TestSplitConfigValidation:
    def test_every_n_requires_positive_chunk_size(self) -> None:
        with pytest.raises(InvalidInputError):
            SplitConfig(mode=SplitMode.EVERY_N, chunk_size=None)
        with pytest.raises(InvalidInputError):
            SplitConfig(mode=SplitMode.EVERY_N, chunk_size=0)
        with pytest.raises(InvalidInputError):
            SplitConfig(mode=SplitMode.EVERY_N, chunk_size=-2)

    def test_every_n_rejects_bool_chunk_size(self) -> None:
        with pytest.raises(InvalidInputError):
            SplitConfig(mode=SplitMode.EVERY_N, chunk_size=True)  # type: ignore[arg-type]

    def test_ranges_requires_non_empty_ranges(self) -> None:
        with pytest.raises(InvalidInputError):
            SplitConfig(mode=SplitMode.RANGES, ranges=())


class TestSplitPdf:
    def test_split_single_pages_default_config(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "sample.pdf", num_pages=4)
        out_dir = tmp_path / "parts"

        result = split_pdf(src, out_dir)

        assert result.operation == "split_pdf"
        assert result.status == OperationStatus.SUCCESS
        assert result.input_paths == (src.resolve(),)
        assert len(result.output_paths) == 4
        assert result.metrics["source_pages"] == 4
        assert result.metrics["parts_created"] == 4
        assert result.metrics["mode"] == SplitMode.SINGLE_PAGES.value
        assert result.metrics["total_output_bytes"] == sum(
            p.stat().st_size for p in result.output_paths
        )

        for idx, part in enumerate(result.output_paths, start=1):
            assert part.name == f"sample_part_{idx:04d}.pdf"
            texts = _page_texts(part)
            assert len(texts) == 1
            assert f"Synthetic Page {idx} of 4" in texts[0]

    def test_split_every_n_with_uneven_remainder(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "five.pdf", num_pages=5)
        out_dir = tmp_path / "chunks"
        cfg = SplitConfig(mode=SplitMode.EVERY_N, chunk_size=2)

        result = split_pdf(src, out_dir, cfg)

        assert len(result.output_paths) == 3
        assert result.metrics["parts_created"] == 3
        assert result.metrics["mode"] == SplitMode.EVERY_N.value

        page_counts = [len(_page_texts(part)) for part in result.output_paths]
        assert page_counts == [2, 2, 1]
        assert "Synthetic Page 1 of 5" in _page_texts(result.output_paths[0])[0]
        assert "Synthetic Page 2 of 5" in _page_texts(result.output_paths[0])[1]
        assert "Synthetic Page 3 of 5" in _page_texts(result.output_paths[1])[0]
        assert "Synthetic Page 4 of 5" in _page_texts(result.output_paths[1])[1]
        assert "Synthetic Page 5 of 5" in _page_texts(result.output_paths[2])[0]

    def test_split_ranges_with_custom_prefix(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=5)
        out_dir = tmp_path / "ranges_out"
        cfg = SplitConfig(
            mode=SplitMode.RANGES,
            ranges=("1-2", "4-5"),
            prefix="chapter",
        )

        result = split_pdf(src, out_dir, cfg)

        assert [p.name for p in result.output_paths] == [
            "chapter_part_0001.pdf",
            "chapter_part_0002.pdf",
        ]
        assert result.metrics["parts_created"] == 2
        assert result.metrics["mode"] == SplitMode.RANGES.value

        part1_texts = _page_texts(result.output_paths[0])
        part2_texts = _page_texts(result.output_paths[1])
        assert len(part1_texts) == 2
        assert "Synthetic Page 1 of 5" in part1_texts[0]
        assert "Synthetic Page 2 of 5" in part1_texts[1]
        assert len(part2_texts) == 2
        assert "Synthetic Page 4 of 5" in part2_texts[0]
        assert "Synthetic Page 5 of 5" in part2_texts[1]

    def test_split_prevalidates_overwrite_no_partial_output(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "report.pdf", num_pages=3)
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        existing_part2 = out_dir / "report_part_0002.pdf"
        existing_part2.write_bytes(b"existing sentinel")

        with pytest.raises(OutputExistsError):
            split_pdf(src, out_dir, SplitConfig(mode=SplitMode.SINGLE_PAGES))

        assert not (out_dir / "report_part_0001.pdf").exists()
        assert not (out_dir / "report_part_0003.pdf").exists()
        assert existing_part2.read_bytes() == b"existing sentinel"

    def test_split_invalid_range_raises(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=3)
        cfg = SplitConfig(mode=SplitMode.RANGES, ranges=("1-2", "5"))

        with pytest.raises(InvalidPageRangeError):
            split_pdf(src, tmp_path / "out", cfg)

    def test_split_missing_and_corrupted_pdf(self, tmp_path: Path) -> None:
        with pytest.raises(PdfNotFoundError):
            split_pdf(tmp_path / "missing.pdf", tmp_path / "out")

        corrupted = create_corrupted_pdf(tmp_path / "broken.pdf")
        with pytest.raises(CorruptedPdfError):
            split_pdf(corrupted, tmp_path / "out")

    def test_split_encrypted_pdf_with_and_without_password(self, tmp_path: Path) -> None:
        encrypted = create_encrypted_pdf(tmp_path / "secret.pdf", user_password="secret123")

        with pytest.raises(EncryptedPdfError):
            split_pdf(encrypted, tmp_path / "out_fail")

        result = split_pdf(
            encrypted,
            tmp_path / "out_ok",
            SplitConfig(password="secret123"),
        )
        assert len(result.output_paths) == 2
        assert "Confidential page 1" in _page_texts(result.output_paths[0])[0]
        assert "Confidential page 2" in _page_texts(result.output_paths[1])[0]


class TestMergePdfs:
    def test_merge_three_pdfs_preserves_page_count_and_order(self, tmp_path: Path) -> None:
        pdf1 = create_multipage_pdf(tmp_path / "a.pdf", num_pages=2)
        pdf2 = create_multipage_pdf(tmp_path / "b.pdf", num_pages=1)
        pdf3 = create_multipage_pdf(tmp_path / "c.pdf", num_pages=3)
        out = tmp_path / "merged.pdf"

        result = merge_pdfs([pdf1, pdf2, pdf3], out)

        assert result.operation == "merge_pdfs"
        assert result.status == OperationStatus.SUCCESS
        assert result.input_paths == (pdf1.resolve(), pdf2.resolve(), pdf3.resolve())
        assert result.output_paths == (out.resolve(),)
        assert result.metrics["input_files"] == 3
        assert result.metrics["total_pages"] == 6
        assert result.metrics["output_bytes"] == out.stat().st_size

        texts = _page_texts(out)
        assert len(texts) == 6
        assert "Synthetic Page 1 of 2" in texts[0]
        assert "Synthetic Page 2 of 2" in texts[1]
        assert "Synthetic Page 1 of 1" in texts[2]
        assert "Synthetic Page 1 of 3" in texts[3]
        assert "Synthetic Page 2 of 3" in texts[4]
        assert "Synthetic Page 3 of 3" in texts[5]

    def test_merge_with_encrypted_pdf(self, tmp_path: Path) -> None:
        plain = create_multipage_pdf(tmp_path / "plain.pdf", num_pages=2)
        encrypted = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="secret123")
        out_fail = tmp_path / "fail.pdf"
        out_ok = tmp_path / "ok.pdf"

        with pytest.raises(EncryptedPdfError):
            merge_pdfs([plain, encrypted], out_fail)
        assert not out_fail.exists()

        result = merge_pdfs(
            [plain, encrypted],
            out_ok,
            passwords=[None, "secret123"],
        )
        assert result.metrics["total_pages"] == 4
        texts = _page_texts(out_ok)
        assert "Synthetic Page 1 of 2" in texts[0]
        assert "Synthetic Page 2 of 2" in texts[1]
        assert "Confidential page 1" in texts[2]
        assert "Confidential page 2" in texts[3]

    def test_merge_rejects_fewer_than_two_inputs(self, tmp_path: Path) -> None:
        single = create_multipage_pdf(tmp_path / "only.pdf", num_pages=2)

        with pytest.raises(InvalidInputError):
            merge_pdfs([], tmp_path / "out.pdf")
        with pytest.raises(InvalidInputError):
            merge_pdfs([single], tmp_path / "out.pdf")

    def test_merge_rejects_mismatched_passwords_length(self, tmp_path: Path) -> None:
        pdf1 = create_multipage_pdf(tmp_path / "a.pdf", num_pages=1)
        pdf2 = create_multipage_pdf(tmp_path / "b.pdf", num_pages=1)

        with pytest.raises(InvalidInputError):
            merge_pdfs([pdf1, pdf2], tmp_path / "out.pdf", passwords=[None])

    def test_merge_refuses_to_overwrite_input(self, tmp_path: Path) -> None:
        pdf1 = create_multipage_pdf(tmp_path / "a.pdf", num_pages=1)
        pdf2 = create_multipage_pdf(tmp_path / "b.pdf", num_pages=1)

        with pytest.raises(UnsafeOverwriteError):
            merge_pdfs([pdf1, pdf2], pdf1, allow_overwrite=True)

    def test_merge_refuses_existing_output_without_allow_overwrite(
        self, tmp_path: Path
    ) -> None:
        pdf1 = create_multipage_pdf(tmp_path / "a.pdf", num_pages=1)
        pdf2 = create_multipage_pdf(tmp_path / "b.pdf", num_pages=1)
        out = tmp_path / "existing.pdf"
        out.write_bytes(b"keep me")

        with pytest.raises(OutputExistsError):
            merge_pdfs([pdf1, pdf2], out)
        assert out.read_bytes() == b"keep me"

    def test_merge_missing_and_corrupted_pdf(self, tmp_path: Path) -> None:
        pdf1 = create_multipage_pdf(tmp_path / "a.pdf", num_pages=1)
        missing = tmp_path / "missing.pdf"
        corrupted = create_corrupted_pdf(tmp_path / "broken.pdf")

        with pytest.raises(PdfNotFoundError):
            merge_pdfs([pdf1, missing], tmp_path / "out1.pdf")

        with pytest.raises(CorruptedPdfError):
            merge_pdfs([pdf1, corrupted], tmp_path / "out2.pdf")
