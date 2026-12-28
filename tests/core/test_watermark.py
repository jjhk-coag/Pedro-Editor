"""Unit tests for PDF watermarking and header/footer page numbering."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from pedro_editor.core import (
    InvalidInputError,
    OperationStatus,
    PageNumberConfig,
    PageNumberPosition,
    WatermarkConfig,
    apply_page_numbers,
    apply_watermark,
)
from tests.fixtures.pdf_factory import create_multipage_pdf


def test_text_and_tiled_image_watermark(tmp_path: Path) -> None:
    src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=3)
    orig_bytes = src.read_bytes()
    out_text = tmp_path / "wm_text.pdf"
    out_img = tmp_path / "wm_img.pdf"

    res1 = apply_watermark(
        src,
        out_text,
        WatermarkConfig(text="POUFNE / DRAFT", opacity=0.3, rotation=35.0, pages="1,3"),
    )
    assert res1.status is OperationStatus.SUCCESS
    assert res1.metrics["pages_watermarked"] == 2
    assert src.read_bytes() == orig_bytes
    with pymupdf.open(out_text) as doc:
        assert len(doc[0].get_images()) >= 1
        assert len(doc[1].get_images()) == 0
        assert len(doc[2].get_images()) >= 1

    logo = tmp_path / "logo.png"
    Image.new("RGBA", (80, 40), (20, 100, 220, 255)).save(logo)
    res2 = apply_watermark(
        src,
        out_img,
        WatermarkConfig(image_path=logo, opacity=0.2, rotation=0.0, tiled=True),
    )
    assert res2.status is OperationStatus.SUCCESS
    assert res2.metrics["pages_watermarked"] == 3
    with pymupdf.open(out_img) as doc:
        assert len(doc[0].get_images()) >= 1


def test_page_numbers_ascii_and_polish(tmp_path: Path) -> None:
    src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=3)
    out_ascii = tmp_path / "num_ascii.pdf"
    out_pl = tmp_path / "num_pl.pdf"

    res1 = apply_page_numbers(
        src,
        out_ascii,
        PageNumberConfig(
            template="Page {n} / {total}",
            position=PageNumberPosition.BOTTOM_CENTER,
            start_number=1,
        ),
    )
    assert res1.status is OperationStatus.SUCCESS
    assert res1.metrics["pages_numbered"] == 3
    with pymupdf.open(out_ascii) as doc:
        assert "Page 1 / 3" in doc[0].get_text()
        assert "Page 3 / 3" in doc[2].get_text()

    res2 = apply_page_numbers(
        src,
        out_pl,
        PageNumberConfig(
            template="Strona {n} z {total} — zał.",
            position=PageNumberPosition.TOP_RIGHT,
        ),
    )
    assert res2.status is OperationStatus.SUCCESS
    assert res2.metrics["pages_numbered"] == 3
    with pymupdf.open(out_pl) as doc:
        assert len(doc[0].get_images()) >= 1


def test_watermark_validation_errors() -> None:
    with pytest.raises(InvalidInputError):
        WatermarkConfig()
    with pytest.raises(InvalidInputError):
        WatermarkConfig(text="Hi", image_path=Path("x.png"))
    with pytest.raises(InvalidInputError):
        WatermarkConfig(text="Hi", opacity=0.01)
    with pytest.raises(InvalidInputError):
        PageNumberConfig(template="   ")
