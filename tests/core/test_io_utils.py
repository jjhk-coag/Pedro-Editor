"""Unit tests for core I/O safety, atomic writes, PDF loading, and page-range parsing."""

from pathlib import Path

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
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_dir,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
)


class TestEnsureSafeOutputPath:
    def test_allows_new_output_path(self, tmp_path: Path) -> None:
        src = tmp_path / "in.pdf"
        out = tmp_path / "out.pdf"
        src.write_bytes(b"data")
        assert ensure_safe_output_path(out, [src]) == out.resolve()

    def test_rejects_overwriting_input(self, tmp_path: Path) -> None:
        src = tmp_path / "same.pdf"
        src.write_bytes(b"data")
        with pytest.raises(UnsafeOverwriteError):
            ensure_safe_output_path(src, [src], allow_overwrite=True)

    def test_rejects_existing_output_without_flag(self, tmp_path: Path) -> None:
        src = tmp_path / "in.pdf"
        out = tmp_path / "existing.pdf"
        src.write_bytes(b"in")
        out.write_bytes(b"old")
        with pytest.raises(OutputExistsError):
            ensure_safe_output_path(out, [src])

    def test_allows_existing_output_with_flag(self, tmp_path: Path) -> None:
        src = tmp_path / "in.pdf"
        out = tmp_path / "existing.pdf"
        src.write_bytes(b"in")
        out.write_bytes(b"old")
        assert ensure_safe_output_path(out, [src], allow_overwrite=True) == out.resolve()

    def test_rejects_directory_as_output(self, tmp_path: Path) -> None:
        out_dir = tmp_path / "folder"
        out_dir.mkdir()
        with pytest.raises(InvalidInputError):
            ensure_safe_output_path(out_dir, [])


class TestEnsureSafeOutputDir:
    def test_creates_nested_directory(self, tmp_path: Path) -> None:
        target = tmp_path / "a" / "b" / "out"
        resolved = ensure_safe_output_dir(target)
        assert resolved.is_dir()

    def test_rejects_existing_file(self, tmp_path: Path) -> None:
        file_path = tmp_path / "not_a_dir.txt"
        file_path.write_text("hi", encoding="utf-8")
        with pytest.raises(InvalidInputError):
            ensure_safe_output_dir(file_path)


class TestAtomicOutputPath:
    def test_preserves_suffix_and_commits(self, tmp_path: Path) -> None:
        target = tmp_path / "result.pdf"
        with atomic_output_path(target) as tmp:
            assert tmp.suffix == ".pdf"
            assert tmp.parent == target.parent
            tmp.write_bytes(b"new-content")
            assert not target.exists()

        assert target.read_bytes() == b"new-content"

    def test_cleans_up_temp_on_exception(self, tmp_path: Path) -> None:
        target = tmp_path / "failed.pdf"
        created_tmp: Path | None = None
        with pytest.raises(RuntimeError, match="boom"), atomic_output_path(target) as tmp:
            created_tmp = tmp
            tmp.write_bytes(b"partial")
            raise RuntimeError("boom")

        assert created_tmp is not None
        assert not created_tmp.exists()
        assert not target.exists()


class TestOpenPdf:
    def test_opens_valid_pdf(self, tmp_path: Path) -> None:
        pdf = create_multipage_pdf(tmp_path / "valid.pdf", num_pages=3)
        with open_pdf(pdf) as doc:
            assert doc.page_count == 3

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(PdfNotFoundError):
            open_pdf(tmp_path / "missing.pdf")

    def test_corrupted_file_raises(self, tmp_path: Path) -> None:
        bad = create_corrupted_pdf(tmp_path / "bad.pdf")
        with pytest.raises(CorruptedPdfError):
            open_pdf(bad)

    def test_encrypted_pdf_handling(self, tmp_path: Path) -> None:
        enc = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw42")
        with pytest.raises(EncryptedPdfError):
            open_pdf(enc)
        with pytest.raises(EncryptedPdfError):
            open_pdf(enc, password="wrong")
        with open_pdf(enc, password="pw42") as doc:
            assert doc.page_count == 2

    def test_zero_byte_pdf_raises_corrupted_or_empty(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty.pdf"
        empty.write_bytes(b"")
        with pytest.raises((CorruptedPdfError, EmptyPdfError)):
            open_pdf(empty)


class TestParsePageRange:
    def test_none_returns_all_pages(self) -> None:
        assert parse_page_range(None, 4) == [0, 1, 2, 3]

    def test_parses_single_ranges_and_deduplicates(self) -> None:
        assert parse_page_range("1, 3-5, 4, 2", 6) == [0, 1, 2, 3, 4]

    @pytest.mark.parametrize(
        "spec",
        ["", "   ", "0", "7", "5-2", "1-", "-3", "abc", "1,,2", "1-2-3"],
    )
    def test_rejects_invalid_specs(self, spec: str) -> None:
        with pytest.raises(InvalidPageRangeError):
            parse_page_range(spec, 5)
