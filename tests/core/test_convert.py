"""Tests for PDF <-> Image conversion engine and ConverterRegistry."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from pedro_editor.core.convert import (
    SUPPORTED_IMAGE_EXTENSIONS,
    ConverterRegistry,
    ImagesToPdfConfig,
    OutputImageFormat,
    PdfToImagesConfig,
    create_default_registry,
    images_to_pdf,
    pdf_to_images,
)
from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidInputError,
    OutputExistsError,
    PdfNotFoundError,
    UnsafeOverwriteError,
    UnsupportedFormatError,
)
from pedro_editor.core.models import OperationStatus
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
    create_multipage_tiff,
    create_sample_image,
)


class TestPdfToImages:
    """Tests for rendering PDF pages to raster images."""

    @pytest.mark.parametrize(
        ("fmt", "expected_pillow_format"),
        [
            (OutputImageFormat.PNG, "PNG"),
            (OutputImageFormat.JPG, "JPEG"),
            (OutputImageFormat.WEBP, "WEBP"),
            (OutputImageFormat.TIFF, "TIFF"),
        ],
    )
    def test_all_pages_supported_formats(
        self,
        tmp_path: Path,
        fmt: OutputImageFormat,
        expected_pillow_format: str,
    ) -> None:
        pdf_path = create_multipage_pdf(tmp_path / "source.pdf", num_pages=3)
        out_dir = tmp_path / f"out_{fmt.value}"

        result = pdf_to_images(
            pdf_path,
            out_dir,
            PdfToImagesConfig(output_format=fmt, dpi=100),
        )

        assert result.operation == "pdf_to_images"
        assert result.status is OperationStatus.SUCCESS
        assert result.input_paths == (pdf_path.resolve(),)
        assert len(result.output_paths) == 3
        assert result.metrics["pages_exported"] == 3
        assert result.metrics["dpi"] == 100
        assert result.metrics["format"] == fmt.value
        assert result.metrics["total_output_bytes"] > 0

        for idx, img_path in enumerate(result.output_paths, start=1):
            assert img_path.name == f"source_page_{idx:04d}.{fmt.value}"
            assert img_path.is_file()
            with Image.open(img_path) as img:
                assert img.format == expected_pillow_format

    def test_page_range_and_custom_prefix(self, tmp_path: Path) -> None:
        pdf_path = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=5)
        out_dir = tmp_path / "selected"

        result = pdf_to_images(
            pdf_path,
            out_dir,
            PdfToImagesConfig(pages="1,3", prefix="sheet"),
        )

        assert [p.name for p in result.output_paths] == [
            "sheet_page_0001.png",
            "sheet_page_0003.png",
        ]
        assert result.metrics["pages_exported"] == 2

    def test_dpi_scaling_increases_dimensions(self, tmp_path: Path) -> None:
        pdf_path = create_multipage_pdf(tmp_path / "scale.pdf", num_pages=1)

        res_low = pdf_to_images(pdf_path, tmp_path / "low", PdfToImagesConfig(dpi=72))
        res_high = pdf_to_images(pdf_path, tmp_path / "high", PdfToImagesConfig(dpi=216))

        with Image.open(res_low.output_paths[0]) as img_low:
            low_size = img_low.size
        with Image.open(res_high.output_paths[0]) as img_high:
            high_size = img_high.size

        assert high_size[0] > low_size[0] * 2.5
        assert high_size[1] > low_size[1] * 2.5

    def test_overwrite_refused_then_allowed(self, tmp_path: Path) -> None:
        pdf_path = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=2)
        out_dir = tmp_path / "out"

        first = pdf_to_images(pdf_path, out_dir, PdfToImagesConfig(dpi=72))
        assert len(first.output_paths) == 2

        with pytest.raises(OutputExistsError):
            pdf_to_images(pdf_path, out_dir, PdfToImagesConfig(dpi=72, allow_overwrite=False))

        second = pdf_to_images(
            pdf_path,
            out_dir,
            PdfToImagesConfig(dpi=96, allow_overwrite=True),
        )
        assert len(second.output_paths) == 2
        assert second.metrics["dpi"] == 96

    def test_encrypted_pdf_handling(self, tmp_path: Path) -> None:
        enc_pdf = create_encrypted_pdf(tmp_path / "secret.pdf", user_password="pw123")
        out_dir = tmp_path / "out"

        with pytest.raises(EncryptedPdfError):
            pdf_to_images(enc_pdf, out_dir)

        with pytest.raises(EncryptedPdfError):
            pdf_to_images(enc_pdf, out_dir, PdfToImagesConfig(password="wrong"))

        result = pdf_to_images(enc_pdf, out_dir, PdfToImagesConfig(password="pw123", dpi=72))
        assert len(result.output_paths) == 2

    def test_corrupted_and_missing_pdf_errors(self, tmp_path: Path) -> None:
        bad_pdf = create_corrupted_pdf(tmp_path / "bad.pdf")
        with pytest.raises(CorruptedPdfError):
            pdf_to_images(bad_pdf, tmp_path / "out_bad")

        with pytest.raises(PdfNotFoundError):
            pdf_to_images(tmp_path / "does_not_exist.pdf", tmp_path / "out_missing")

    @pytest.mark.parametrize("bad_dpi", [0, 35, 601, 1200])
    def test_invalid_dpi_raises(self, bad_dpi: int) -> None:
        with pytest.raises(InvalidInputError):
            PdfToImagesConfig(dpi=bad_dpi)

    @pytest.mark.parametrize("bad_quality", [0, -5, 101])
    def test_invalid_jpeg_quality_raises(self, bad_quality: int) -> None:
        with pytest.raises(InvalidInputError):
            PdfToImagesConfig(jpeg_quality=bad_quality)


class TestImagesToPdf:
    """Tests for assembling images (including multi-page TIFF) into PDF."""

    def test_mixed_images_and_multipage_tiff_auto_size(self, tmp_path: Path) -> None:
        png = create_sample_image(tmp_path / "a.png", size=(400, 300), fmt="PNG", mode="RGB")
        jpg = create_sample_image(tmp_path / "b.jpg", size=(600, 800), fmt="JPEG", mode="RGB")
        rgba = create_sample_image(tmp_path / "c.png", size=(500, 500), fmt="PNG", mode="RGBA")
        tiff = create_multipage_tiff(tmp_path / "scan.tiff", num_frames=3, size=(800, 600))
        out_pdf = tmp_path / "assembled.pdf"

        inputs = [png, jpg, rgba, tiff]
        result = images_to_pdf(inputs, out_pdf, ImagesToPdfConfig(page_size="auto", dpi=100))

        assert result.operation == "images_to_pdf"
        assert result.status is OperationStatus.SUCCESS
        assert result.output_paths == (out_pdf.resolve(),)
        assert result.metrics["input_files"] == 4
        assert result.metrics["pages_created"] == 6  # 1 + 1 + 1 + 3 TIFF frames
        assert result.metrics["output_bytes"] == out_pdf.stat().st_size

        with pymupdf.open(out_pdf) as doc:
            assert doc.page_count == 6
            # First page: 400x300 px at 100 DPI -> 288x216 pt
            rect = doc[0].rect
            assert rect.width == pytest.approx(288.0, abs=0.5)
            assert rect.height == pytest.approx(216.0, abs=0.5)

    def test_a4_page_size_mode(self, tmp_path: Path) -> None:
        png = create_sample_image(tmp_path / "a.png", size=(800, 400), fmt="PNG")
        out_pdf = tmp_path / "a4.pdf"

        result = images_to_pdf([png], out_pdf, ImagesToPdfConfig(page_size="A4"))
        assert result.metrics["pages_created"] == 1

        with pymupdf.open(out_pdf) as doc:
            assert doc.page_count == 1
            assert doc[0].rect.width == pytest.approx(595.28, abs=0.5)
            assert doc[0].rect.height == pytest.approx(841.89, abs=0.5)

    def test_refuses_overwriting_input_file(self, tmp_path: Path) -> None:
        img = create_sample_image(tmp_path / "input.png", size=(320, 320), fmt="PNG")
        with pytest.raises(UnsafeOverwriteError):
            images_to_pdf([img], img, ImagesToPdfConfig(allow_overwrite=True))

    def test_overwrite_existing_output_requires_flag(self, tmp_path: Path) -> None:
        img = create_sample_image(tmp_path / "input.png", size=(320, 320), fmt="PNG")
        out_pdf = tmp_path / "out.pdf"
        images_to_pdf([img], out_pdf)

        with pytest.raises(OutputExistsError):
            images_to_pdf([img], out_pdf)

        result = images_to_pdf([img], out_pdf, ImagesToPdfConfig(allow_overwrite=True))
        assert result.status is OperationStatus.SUCCESS

    def test_validation_errors(self, tmp_path: Path) -> None:
        out_pdf = tmp_path / "out.pdf"

        with pytest.raises(InvalidInputError):
            images_to_pdf([], out_pdf)

        missing = tmp_path / "missing.png"
        with pytest.raises(InvalidInputError):
            images_to_pdf([missing], out_pdf)

        unsupported = tmp_path / "notes.txt"
        unsupported.write_text("not an image", encoding="utf-8")
        with pytest.raises(UnsupportedFormatError):
            images_to_pdf([unsupported], out_pdf)

    @pytest.mark.parametrize("bad_size", ["A5", "tabloid", ""])
    def test_invalid_page_size_raises(self, bad_size: str) -> None:
        with pytest.raises(InvalidInputError):
            ImagesToPdfConfig(page_size=bad_size)

    @pytest.mark.parametrize("bad_dpi", [10, 601])
    def test_invalid_config_dpi_raises(self, bad_dpi: int) -> None:
        with pytest.raises(InvalidInputError):
            ImagesToPdfConfig(dpi=bad_dpi)


class TestConverterRegistry:
    """Tests for extensible ConverterRegistry."""

    def test_default_registry_pairs_and_handlers(self) -> None:
        registry = create_default_registry()
        pairs = registry.supported_pairs()

        assert pairs == sorted(pairs)
        for target in (".png", ".jpg", ".jpeg", ".tiff", ".tif", ".webp"):
            assert registry.get(".pdf", target) is pdf_to_images
        for source in SUPPORTED_IMAGE_EXTENSIONS:
            assert registry.get(source, ".pdf") is images_to_pdf

    def test_extension_normalization_and_custom_handler(self) -> None:
        registry = ConverterRegistry()

        def dummy_handler() -> str:
            return "ok"

        registry.register("DOCX", " .PDF ", dummy_handler)

        assert registry.get(".docx", ".pdf") is dummy_handler
        assert registry.get("docx", "PDF") is dummy_handler
        assert registry.get(".odt", ".pdf") is None
        assert registry.supported_pairs() == [(".docx", ".pdf")]

    def test_invalid_extension_rejected(self) -> None:
        registry = ConverterRegistry()
        with pytest.raises(InvalidInputError):
            registry.register("  ", ".pdf", lambda: None)
        with pytest.raises(InvalidInputError):
            registry.get(".", ".pdf")
