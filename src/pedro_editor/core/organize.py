"""Page rotation and reordering operations for PDF documents."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from pedro_editor.core.exceptions import InvalidInputError, InvalidPageRangeError
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import OperationResult

VALID_ROTATION_ANGLES: frozenset[int] = frozenset({90, 180, 270})


def _validate_page_order(new_order: Sequence[int], total_pages: int) -> list[int]:
    """Validate that ``new_order`` is an exact 1-based permutation of ``1..total_pages``."""
    order = list(new_order)
    if not order:
        raise InvalidPageRangeError("Page order cannot be empty.")

    for item in order:
        if isinstance(item, bool) or not isinstance(item, int):
            raise InvalidPageRangeError(
                f"Page order entries must be integers (not bool), got {item!r}."
            )

    expected = set(range(1, total_pages + 1))
    seen: set[int] = set()
    duplicates: list[int] = []
    out_of_range: list[int] = []

    for page_num in order:
        if page_num < 1 or page_num > total_pages:
            out_of_range.append(page_num)
        elif page_num in seen:
            duplicates.append(page_num)
        else:
            seen.add(page_num)

    if out_of_range:
        raise InvalidPageRangeError(
            f"Page order contains out-of-range page numbers {out_of_range} "
            f"for {total_pages}-page document."
        )

    if duplicates:
        raise InvalidPageRangeError(
            f"Page order contains duplicate page numbers: {duplicates}."
        )

    if len(order) != total_pages or seen != expected:
        missing = sorted(expected - seen)
        raise InvalidPageRangeError(
            f"Page order must be a permutation of 1..{total_pages}; "
            f"missing pages: {missing}."
        )

    return order


def rotate_pages(
    input_pdf: Path,
    output_pdf: Path,
    angle: int,
    *,
    pages: str | None = None,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Rotate selected pages (or all pages) by a clockwise multiple of 90 degrees.

    Args:
        input_pdf: Source PDF path.
        output_pdf: Destination PDF path (must differ from ``input_pdf``).
        angle: Clockwise rotation angle in degrees; must be 90, 180, or 270.
        pages: Optional 1-based page range string (e.g. ``"1,3,5-7"``). ``None`` rotates all pages.
        allow_overwrite: Whether to replace an existing ``output_pdf`` (never ``input_pdf``).
        password: Optional password for encrypted PDFs.

    Returns:
        OperationResult with ``source_pages``, ``pages_rotated``, ``angle``, and ``output_bytes``.
    """
    if isinstance(angle, bool) or not isinstance(angle, int) or angle not in VALID_ROTATION_ANGLES:
        raise InvalidInputError(
            f"Invalid rotation angle {angle!r}. Must be one of {sorted(VALID_ROTATION_ANGLES)}."
        )

    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=allow_overwrite,
    )

    with atomic_output_path(resolved_output) as tmp_path, open_pdf(
        input_pdf, password=password
    ) as doc:
        source_pages = doc.page_count
        selected = parse_page_range(pages, source_pages)
        for idx in selected:
            page = doc[idx]
            page.set_rotation((page.rotation + angle) % 360)
        doc.save(tmp_path, garbage=4, deflate=True)

    return OperationResult(
        operation="rotate_pages",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        metrics={
            "source_pages": source_pages,
            "pages_rotated": len(selected),
            "angle": angle,
            "output_bytes": resolved_output.stat().st_size,
        },
    )


def reorder_pages(
    input_pdf: Path,
    output_pdf: Path,
    new_order: Sequence[int],
    *,
    allow_overwrite: bool = False,
    password: str | None = None,
) -> OperationResult:
    """Reorder all pages of a PDF according to an explicit 1-based permutation.

    Args:
        input_pdf: Source PDF path.
        output_pdf: Destination PDF path (must differ from ``input_pdf``).
        new_order: Exact 1-based permutation of ``1..doc.page_count``.
        allow_overwrite: Whether to replace an existing ``output_pdf`` (never ``input_pdf``).
        password: Optional password for encrypted PDFs.

    Returns:
        OperationResult with ``total_pages``, ``order``, and ``output_bytes``.
    """
    resolved_output = ensure_safe_output_path(
        output_pdf,
        [input_pdf],
        allow_overwrite=allow_overwrite,
    )

    with atomic_output_path(resolved_output) as tmp_path, open_pdf(
        input_pdf, password=password
    ) as doc:
        total_pages = doc.page_count
        validated = _validate_page_order(new_order, total_pages)
        doc.select([p - 1 for p in validated])
        doc.save(tmp_path, garbage=4, deflate=True)

    return OperationResult(
        operation="reorder_pages",
        input_paths=(input_pdf.resolve(),),
        output_paths=(resolved_output,),
        metrics={
            "total_pages": total_pages,
            "order": ",".join(str(p) for p in validated),
            "output_bytes": resolved_output.stat().st_size,
        },
    )
