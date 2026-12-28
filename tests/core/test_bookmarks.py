"""Unit tests for PDF bookmarks (TOC) reader and writer."""

from __future__ import annotations

from pathlib import Path

import pytest

from pedro_editor.core import (
    BookmarkEntry,
    InvalidInputError,
    InvalidPageRangeError,
    OperationStatus,
    read_bookmarks,
    write_bookmarks,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


def test_bookmarks_roundtrip_and_level_normalization(tmp_path: Path) -> None:
    src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=4)
    orig_bytes = src.read_bytes()
    out = tmp_path / "toc.pdf"

    assert read_bookmarks(src) == []

    entries = [
        BookmarkEntry(level=1, title="Cover", page_number=1),
        BookmarkEntry(level=4, title="Subchapter", page_number=2),  # normalized to level 2
        BookmarkEntry(level=1, title="Appendix", page_number=4),
    ]
    res = write_bookmarks(src, out, entries)
    assert res.status is OperationStatus.SUCCESS
    assert res.metrics["bookmarks_written"] == 3
    assert src.read_bytes() == orig_bytes

    loaded = read_bookmarks(out)
    assert [e.title for e in loaded] == ["Cover", "Subchapter", "Appendix"]
    assert [e.level for e in loaded] == [1, 2, 1]
    assert [e.page_number for e in loaded] == [1, 2, 4]


def test_bookmarks_validation_errors(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError):
        BookmarkEntry(level=0, title="Bad", page_number=1)
    with pytest.raises(InvalidInputError):
        BookmarkEntry(level=1, title="   ", page_number=1)

    src = create_multipage_pdf(tmp_path / "small.pdf", num_pages=2)
    with pytest.raises(InvalidPageRangeError):
        write_bookmarks(
            src,
            tmp_path / "bad.pdf",
            [BookmarkEntry(level=1, title="X", page_number=5)],
        )
