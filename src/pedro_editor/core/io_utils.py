"""Non-destructive file safety, atomic writes, PDF loading, and page-range parsing."""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pymupdf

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


def ensure_safe_output_path(
    output_path: Path,
    input_paths: Sequence[Path],
    *,
    allow_overwrite: bool = False,
) -> Path:
    """Validate that writing to ``output_path`` cannot destroy any input file.

    Raises:
        UnsafeOverwriteError: If ``output_path`` resolves to any path in ``input_paths``.
        OutputExistsError: If ``output_path`` already exists and ``allow_overwrite`` is False.
    """
    resolved_output = output_path.resolve()
    resolved_inputs = {p.resolve() for p in input_paths}

    if resolved_output in resolved_inputs:
        raise UnsafeOverwriteError(
            f"Refusing to overwrite input file: {output_path}"
        )

    if resolved_output.exists() and resolved_output.is_dir():
        raise InvalidInputError(
            f"Output path points to an existing directory: {output_path}"
        )

    if resolved_output.exists() and not allow_overwrite:
        raise OutputExistsError(
            f"Output file already exists (pass allow_overwrite=True to replace): {output_path}"
        )

    return resolved_output


def ensure_safe_output_dir(output_dir: Path) -> Path:
    """Ensure ``output_dir`` exists and is a directory."""
    resolved = output_dir.resolve()
    if resolved.exists() and not resolved.is_dir():
        raise InvalidInputError(
            f"Output directory path exists and is not a directory: {output_dir}"
        )
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


@contextmanager
def atomic_output_path(target_path: Path) -> Iterator[Path]:
    """Yield a sibling temporary path preserving ``target_path.suffix`` and commit atomically.

    Preserving the original suffix ensures libraries such as PyMuPDF and Pillow infer the
    correct output format. On clean exit, ``os.replace`` atomically moves the temp file
    onto ``target_path``. On exception, any partial temp file is removed.
    """
    resolved_target = target_path.resolve()
    resolved_target.parent.mkdir(parents=True, exist_ok=True)

    tmp_name = f".{resolved_target.stem}.{uuid4().hex[:8]}.tmp{resolved_target.suffix}"
    tmp_path = resolved_target.parent / tmp_name

    try:
        yield tmp_path
        if not tmp_path.exists():
            raise InvalidInputError(
                f"Expected temporary output file was not created: {tmp_path}"
            )
        os.replace(tmp_path, resolved_target)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def open_pdf(path: Path, *, password: str | None = None) -> pymupdf.Document:
    """Open and validate a PDF document safely.

    Callers must manage the returned ``pymupdf.Document`` with a ``with`` block
    so file handles are released promptly (critical on Windows).
    """
    if not path.is_file():
        raise PdfNotFoundError(f"PDF file not found: {path}")

    try:
        doc = pymupdf.open(path)
    except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
        raise CorruptedPdfError(f"Failed to open PDF '{path}': {exc}") from exc

    if doc.needs_pass:
        authenticated = password is not None and bool(doc.authenticate(password))
        if not authenticated:
            doc.close()
            if password is None:
                raise EncryptedPdfError(f"PDF is password-protected: {path}")
            raise EncryptedPdfError(f"Invalid password for PDF: {path}")

    if doc.page_count == 0:
        doc.close()
        raise EmptyPdfError(f"PDF contains no pages: {path}")

    return doc


def parse_page_range(spec: str | None, total_pages: int) -> list[int]:
    """Parse a 1-based page range string into sorted, unique 0-based page indices.

    Examples:
        - ``None`` -> ``[0, 1, ..., total_pages - 1]``
        - ``"1,3,5-7"`` -> ``[0, 2, 4, 5, 6]``
    """
    if total_pages < 1:
        raise InvalidPageRangeError(f"total_pages must be >= 1, got {total_pages}")

    if spec is None:
        return list(range(total_pages))

    cleaned = spec.strip()
    if not cleaned:
        raise InvalidPageRangeError("Page range specification cannot be empty.")

    selected: set[int] = set()
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            raise InvalidPageRangeError(f"Empty token in page range: {spec!r}")

        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2 or not bounds[0].strip() or not bounds[1].strip():
                raise InvalidPageRangeError(f"Invalid range token {part!r} in {spec!r}")
            start_str, end_str = bounds[0].strip(), bounds[1].strip()
            if not (start_str.isdigit() and end_str.isdigit()):
                raise InvalidPageRangeError(f"Non-numeric range token {part!r} in {spec!r}")
            start, end = int(start_str), int(end_str)
            if start < 1 or end < 1 or start > end or end > total_pages:
                raise InvalidPageRangeError(
                    f"Range {part!r} is out of bounds for {total_pages}-page document."
                )
            selected.update(range(start - 1, end))
        else:
            if not part.isdigit():
                raise InvalidPageRangeError(f"Non-numeric page number {part!r} in {spec!r}")
            page_num = int(part)
            if page_num < 1 or page_num > total_pages:
                raise InvalidPageRangeError(
                    f"Page {page_num} is out of bounds for {total_pages}-page document."
                )
            selected.add(page_num - 1)

    return sorted(selected)
