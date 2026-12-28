"""Unit tests for pedro_editor.core.flatten."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidInputError,
    OutputExistsError,
    PdfNotFoundError,
    UnsafeOverwriteError,
)
from pedro_editor.core.flatten import FlattenConfig, FlattenMode, flatten_pdf
from pedro_editor.core.models import OperationStatus
from tests.fixtures.pdf_factory import (
    create_annotated_form_pdf,
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
)


def test_vector_flatten_removes_annots_and_widgets_and_preserves_visuals(tmp_path: Path) -> None:
    src = create_annotated_form_pdf(tmp_path / "annotated.pdf")
    dst = tmp_path / "flattened_vector.pdf"

    result = flatten_pdf(src, dst, FlattenConfig(mode=FlattenMode.VECTOR))

    assert result.operation == "flatten_pdf"
    assert result.status is OperationStatus.SUCCESS
    assert result.input_paths == (src.resolve(),)
    assert result.output_paths == (dst.resolve(),)
    assert result.metrics["mode"] == "vector"
    assert result.metrics["pages"] == 1
    assert int(result.metrics["annotations_before"]) >= 2
    assert int(result.metrics["widgets_before"]) >= 1
    assert result.metrics["annotations_after"] == 0
    assert result.metrics["widgets_after"] == 0
    assert int(result.metrics["output_bytes"]) > 0

    with pymupdf.open(dst) as out_doc:
        page = out_doc[0]
        assert page.annots() is None or sum(1 for _ in page.annots()) == 0
        assert page.widgets() is None or sum(1 for _ in page.widgets()) == 0
        pix = page.get_pixmap(dpi=72, alpha=False)
        # Ensure the rendered page is non-blank (contains non-white pixels)
        samples = pix.samples
        assert any(channel < 245 for channel in samples)


def test_raster_flatten_removes_annots_widgets_text_and_preserves_dimensions(
    tmp_path: Path,
) -> None:
    src = create_annotated_form_pdf(tmp_path / "annotated.pdf")
    dst = tmp_path / "flattened_raster.pdf"

    with pymupdf.open(src) as src_doc:
        expected_dims = [(p.rect.width, p.rect.height) for p in src_doc]

    result = flatten_pdf(src, dst, FlattenConfig(mode=FlattenMode.RASTER, raster_dpi=150))

    assert result.status is OperationStatus.SUCCESS
    assert result.metrics["mode"] == "raster"
    assert result.metrics["annotations_after"] == 0
    assert result.metrics["widgets_after"] == 0
    assert int(result.metrics["output_bytes"]) > 0

    with pymupdf.open(dst) as out_doc:
        assert out_doc.page_count == len(expected_dims)
        for page, (exp_w, exp_h) in zip(out_doc, expected_dims, strict=True):
            assert page.rect.width == pytest.approx(exp_w)
            assert page.rect.height == pytest.approx(exp_h)
            assert page.get_text("text").strip() == ""
            assert page.annots() is None or sum(1 for _ in page.annots()) == 0
            assert page.widgets() is None or sum(1 for _ in page.widgets()) == 0


def test_selective_vector_flatten_keeps_widgets(tmp_path: Path) -> None:
    src = create_annotated_form_pdf(tmp_path / "annotated.pdf")
    dst = tmp_path / "selective.pdf"

    cfg = FlattenConfig(
        mode=FlattenMode.VECTOR,
        flatten_annotations=True,
        flatten_widgets=False,
    )
    result = flatten_pdf(src, dst, cfg)

    assert result.metrics["annotations_after"] == 0
    assert int(result.metrics["widgets_before"]) >= 1
    assert result.metrics["widgets_after"] == result.metrics["widgets_before"]


def test_vector_flatten_strips_ocg_layers(tmp_path: Path) -> None:
    src = tmp_path / "layered.pdf"
    dst = tmp_path / "layered_flat.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=400)
        ocg = doc.add_ocg("Layer 1")
        page.draw_rect(pymupdf.Rect(50, 50, 200, 200), fill=(0.2, 0.5, 0.8), oc=ocg)
        doc.save(src)

    result = flatten_pdf(src, dst, FlattenConfig(mode=FlattenMode.VECTOR))

    assert result.status is OperationStatus.SUCCESS
    with pymupdf.open(dst) as out_doc:
        assert not out_doc.get_ocgs()


def test_flatten_non_destructive_guards(tmp_path: Path) -> None:
    src = create_multipage_pdf(tmp_path / "input.pdf", num_pages=2)
    dst = tmp_path / "existing.pdf"
    dst.write_bytes(b"placeholder")

    with pytest.raises(UnsafeOverwriteError):
        flatten_pdf(src, src)

    with pytest.raises(OutputExistsError):
        flatten_pdf(src, dst)

    result = flatten_pdf(src, dst, FlattenConfig(allow_overwrite=True))
    assert result.status is OperationStatus.SUCCESS


def test_flatten_encrypted_pdf(tmp_path: Path) -> None:
    src = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="secret123")
    dst = tmp_path / "dec_flat.pdf"

    with pytest.raises(EncryptedPdfError):
        flatten_pdf(src, dst)

    result = flatten_pdf(src, dst, FlattenConfig(password="secret123"))
    assert result.status is OperationStatus.SUCCESS
    assert result.metrics["pages"] == 2


def test_flatten_missing_and_corrupted_pdf(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.pdf"
    corrupted = create_corrupted_pdf(tmp_path / "bad.pdf")
    dst = tmp_path / "out.pdf"

    with pytest.raises(PdfNotFoundError):
        flatten_pdf(missing, dst)

    with pytest.raises(CorruptedPdfError):
        flatten_pdf(corrupted, dst)


@pytest.mark.parametrize("bad_dpi", [True, False, 0, 71, 601, -100, "200", 200.5])
def test_flatten_config_rejects_invalid_raster_dpi(bad_dpi: object) -> None:
    with pytest.raises(InvalidInputError):
        FlattenConfig(raster_dpi=bad_dpi)  # type: ignore[arg-type]
