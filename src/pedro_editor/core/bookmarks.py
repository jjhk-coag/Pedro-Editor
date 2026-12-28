"""PDF bookmarks (Table of Contents / outline) reader and writer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pedro_editor.core.exceptions import InvalidInputError, InvalidPageRangeError
from pedro_editor.core.io_utils import atomic_output_path, ensure_safe_output_path, open_pdf
from pedro_editor.core.models import MetricValue, OperationResult, OperationStatus


@dataclass(frozen=True)
class BookmarkEntry:
    """Single outline/TOC bookmark pointing to a 1-based page number."""

    level: int
    title: str
    page_number: int

    def __post_init__(self) -> None:
        if isinstance(self.level, bool) or self.level < 1:
            raise InvalidInputError(f"Bookmark level must be >= 1, got {self.level!r}")
        if isinstance(self.page_number, bool) or self.page_number < 1:
            raise InvalidInputError(
                f"Bookmark page_number must be >= 1, got {self.page_number!r}"
            )
        cleaned = self.title.strip()
        if not cleaned:
            raise InvalidInputError("Bookmark title cannot be empty.")
        object.__setattr__(self, "title", cleaned)


def read_bookmarks(input_path: Path, *, password: str | None = None) -> list[BookmarkEntry]:
    """Read outline bookmarks from ``input_path`` into a list of :class:`BookmarkEntry`."""
    src = Path(input_path)
    entries: list[BookmarkEntry] = []
    with open_pdf(src, password=password) as doc:
        toc = doc.get_toc(simple=True) or []
        for row in toc:
            if len(row) < 3:
                continue
            level = max(1, int(row[0]))
            title = str(row[1]).strip() or f"Page {int(row[2])}"
            page_num = max(1, int(row[2]))
            entries.append(BookmarkEntry(level=level, title=title, page_number=page_num))
    return entries


def normalize_toc_levels(bookmarks: Sequence[BookmarkEntry]) -> list[list[int | str]]:
    """Convert bookmarks into a valid PyMuPDF TOC list ensuring level hierarchy integrity."""
    toc: list[list[int | str]] = []
    prev_level = 0
    for entry in bookmarks:
        level = 1 if prev_level == 0 else min(entry.level, prev_level + 1)
        toc.append([level, entry.title, entry.page_number])
        prev_level = level
    return toc


def write_bookmarks(
    input_path: Path,
    output_path: Path,
    bookmarks: Sequence[BookmarkEntry],
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Replace the outline bookmarks in a non-destructive copy of ``input_path``."""
    src = Path(input_path)
    dst = ensure_safe_output_path(Path(output_path), [src], allow_overwrite=allow_overwrite)

    with open_pdf(src, password=password) as doc:
        page_count = doc.page_count
        for entry in bookmarks:
            if entry.page_number > page_count:
                raise InvalidPageRangeError(
                    f"Bookmark page {entry.page_number} out of range (1..{page_count})."
                )
        toc = normalize_toc_levels(bookmarks)
        doc.set_toc(toc)
        with atomic_output_path(dst) as tmp_path:
            doc.save(tmp_path, garbage=4, deflate=True)

    metrics: dict[str, MetricValue] = {
        "bookmarks_written": len(bookmarks),
    }
    return OperationResult(
        operation="write_bookmarks",
        input_paths=(src.resolve(),),
        output_paths=(dst,),
        status=OperationStatus.SUCCESS,
        metrics=metrics,
    )
