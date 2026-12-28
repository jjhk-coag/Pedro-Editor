"""PDF split and merge operations using safe, atomic, non-destructive I/O."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pymupdf

from pedro_editor.core.exceptions import InvalidInputError
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_dir,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import OperationResult, OperationStatus


class SplitMode(StrEnum):
    """Supported strategies for splitting a PDF document."""

    SINGLE_PAGES = "single_pages"
    EVERY_N = "every_n"
    RANGES = "ranges"


@dataclass(frozen=True)
class SplitConfig:
    """Configuration for :func:`split_pdf`."""

    mode: SplitMode = SplitMode.SINGLE_PAGES
    chunk_size: int | None = None
    ranges: tuple[str, ...] = ()
    prefix: str | None = None
    allow_overwrite: bool = False
    password: str | None = None

    def __post_init__(self) -> None:
        if self.mode == SplitMode.EVERY_N and (
            self.chunk_size is None
            or isinstance(self.chunk_size, bool)
            or self.chunk_size < 1
        ):
            raise InvalidInputError(
                "chunk_size must be a positive integer when mode is EVERY_N."
            )
        if self.mode == SplitMode.RANGES and len(self.ranges) < 1:
            raise InvalidInputError(
                "ranges must contain at least one page range when mode is RANGES."
            )


def _compute_split_groups(page_count: int, config: SplitConfig) -> list[list[int]]:
    """Compute 0-based page index groups for each output PDF part."""
    if config.mode == SplitMode.SINGLE_PAGES:
        return [[idx] for idx in range(page_count)]

    if config.mode == SplitMode.EVERY_N:
        chunk_size = config.chunk_size
        if chunk_size is None or isinstance(chunk_size, bool) or chunk_size < 1:
            raise InvalidInputError(
                "chunk_size must be a positive integer when mode is EVERY_N."
            )
        return [
            list(range(start, min(start + chunk_size, page_count)))
            for start in range(0, page_count, chunk_size)
        ]

    if config.mode == SplitMode.RANGES:
        return [parse_page_range(spec, page_count) for spec in config.ranges]

    raise InvalidInputError(f"Unsupported split mode: {config.mode!r}")


def split_pdf(
    input_pdf: Path,
    output_dir: Path,
    config: SplitConfig | None = None,
) -> OperationResult:
    """Split ``input_pdf`` into multiple PDF files inside ``output_dir``.

    All target paths are pre-validated before any file is written so that an
    overwrite refusal never leaves behind partial output files.
    """
    cfg = config if config is not None else SplitConfig()
    resolved_dir = ensure_safe_output_dir(output_dir)
    prefix = cfg.prefix if cfg.prefix else input_pdf.stem

    written_paths: list[Path] = []
    total_bytes = 0

    with open_pdf(input_pdf, password=cfg.password) as src_doc:
        source_pages = src_doc.page_count
        groups = _compute_split_groups(source_pages, cfg)

        candidate_targets = [
            resolved_dir / f"{prefix}_part_{idx:04d}.pdf"
            for idx in range(1, len(groups) + 1)
        ]
        safe_targets = [
            ensure_safe_output_path(
                target,
                [input_pdf],
                allow_overwrite=cfg.allow_overwrite,
            )
            for target in candidate_targets
        ]

        for group, target in zip(groups, safe_targets, strict=True):
            with atomic_output_path(target) as tmp_path, pymupdf.open() as part_doc:
                for page_idx in group:
                    part_doc.insert_pdf(
                        src_doc,
                        from_page=page_idx,
                        to_page=page_idx,
                    )
                part_doc.save(tmp_path, garbage=4, deflate=True)
            written_paths.append(target)
            total_bytes += target.stat().st_size

    return OperationResult(
        operation="split_pdf",
        input_paths=(input_pdf.resolve(),),
        output_paths=tuple(written_paths),
        status=OperationStatus.SUCCESS,
        metrics={
            "source_pages": source_pages,
            "parts_created": len(written_paths),
            "mode": cfg.mode.value,
            "total_output_bytes": total_bytes,
        },
    )


def merge_pdfs(
    input_pdfs: Sequence[Path],
    output_pdf: Path,
    *,
    allow_overwrite: bool = False,
    passwords: Sequence[str | None] | None = None,
) -> OperationResult:
    """Merge two or more PDF files in order into ``output_pdf``."""
    if len(input_pdfs) < 2:
        raise InvalidInputError("At least 2 input PDF files are required for merging.")

    if passwords is not None and len(passwords) != len(input_pdfs):
        raise InvalidInputError(
            "passwords length must match input_pdfs length when provided."
        )

    resolved_output = ensure_safe_output_path(
        output_pdf,
        input_pdfs,
        allow_overwrite=allow_overwrite,
    )
    pw_list: Sequence[str | None] = (
        passwords if passwords is not None else [None] * len(input_pdfs)
    )

    total_pages = 0
    with atomic_output_path(resolved_output) as tmp_path, pymupdf.open() as merged_doc:
        for pdf_path, pw in zip(input_pdfs, pw_list, strict=True):
            with open_pdf(pdf_path, password=pw) as src_doc:
                merged_doc.insert_pdf(src_doc)
        total_pages = merged_doc.page_count
        merged_doc.save(tmp_path, garbage=4, deflate=True)

    return OperationResult(
        operation="merge_pdfs",
        input_paths=tuple(p.resolve() for p in input_pdfs),
        output_paths=(resolved_output,),
        status=OperationStatus.SUCCESS,
        metrics={
            "input_files": len(input_pdfs),
            "total_pages": total_pages,
            "output_bytes": resolved_output.stat().st_size,
        },
    )
