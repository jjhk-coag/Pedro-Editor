"""Unit tests for permanent PDF redaction engine."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core import (
    InvalidInputError,
    InvalidPageRangeError,
    OperationStatus,
    RedactionBox,
    apply_redactions,
)


def _make_secret_pdf(path: Path) -> Path:
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        page.insert_text((50, 80), "SECRET_TOKEN_98765", fontsize=14)
        page.insert_text((50, 160), "PUBLIC_TEXT_VISIBLE", fontsize=14)
        doc.save(path)
    return path


def test_apply_redactions_removes_underlying_text(tmp_path: Path) -> None:
    src = _make_secret_pdf(tmp_path / "secret.pdf")
    orig_bytes = src.read_bytes()
    out = tmp_path / "redacted.pdf"

    res = apply_redactions(
        src,
        out,
        [RedactionBox(page_number=1, x=40, y=60, width=220, height=35, overlay_text="REDACTED")],
    )
    assert res.status is OperationStatus.SUCCESS
    assert res.metrics["pages_redacted"] == 1
    assert res.metrics["boxes_applied"] == 1
    assert src.read_bytes() == orig_bytes

    with pymupdf.open(out) as doc:
        text = doc[0].get_text()
        assert "SECRET_TOKEN_98765" not in text
        assert "PUBLIC_TEXT_VISIBLE" in text


def test_redaction_validation_errors(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError):
        RedactionBox(page_number=1, x=0, y=0, width=-5, height=10)

    src = _make_secret_pdf(tmp_path / "s.pdf")
    with pytest.raises(InvalidPageRangeError):
        apply_redactions(
            src,
            tmp_path / "out.pdf",
            [RedactionBox(page_number=3, x=10, y=10, width=50, height=20)],
        )
