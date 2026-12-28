"""Tests for DPI-aware PDF compression engine."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pedro_editor.core.compress import (
    CompressionConfig,
    CompressionPreset,
    compress_pdf,
)
from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidInputError,
    OutputExistsError,
    PdfNotFoundError,
    UnsafeOverwriteError,
)
from pedro_editor.core.models import OperationStatus
from tests.fixtures.pdf_factory import (
    create_annotated_form_pdf,
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_image_heavy_pdf,
    create_multipage_pdf,
)

REQUIRED_METRIC_KEYS = {
    "size_before_bytes",
    "size_after_bytes",
    "saved_bytes",
    "reduction_percent",
    "images_inspected",
    "images_recompressed",
    "preset",
    "target_dpi",
    "jpeg_quality",
    "grayscale",
}


class TestCompressionPresetsAndConfig:
    """Validate preset defaults and configuration bounds checking."""

    @pytest.mark.parametrize(
        ("preset", "expected"),
        [
            (CompressionPreset.LIGHT, (200, 85, False)),
            (CompressionPreset.BALANCED, (150, 72, False)),
            (CompressionPreset.STRONG, (110, 55, False)),
            (CompressionPreset.SCAN_GRAYSCALE, (150, 65, True)),
        ],
    )
    def test_preset_defaults(
        self,
        preset: CompressionPreset,
        expected: tuple[int, int, bool],
    ) -> None:
        cfg = CompressionConfig(preset=preset)
        assert cfg.resolved() == expected

    def test_overrides_preset_defaults(self) -> None:
        cfg = CompressionConfig(
            preset=CompressionPreset.BALANCED,
            target_dpi=180,
            jpeg_quality=80,
            grayscale=True,
        )
        assert cfg.resolved() == (180, 80, True)

    @pytest.mark.parametrize("bad_dpi", [0, 35, 601, -100])
    def test_invalid_dpi_raises(self, bad_dpi: int) -> None:
        with pytest.raises(InvalidInputError):
            CompressionConfig(target_dpi=bad_dpi)

    @pytest.mark.parametrize("bad_quality", [0, 9, 96, -5])
    def test_invalid_quality_raises(self, bad_quality: int) -> None:
        with pytest.raises(InvalidInputError):
            CompressionConfig(jpeg_quality=bad_quality)


class TestCompressImageHeavyPdf:
    """Verify compression effectiveness, ordering, and metric accuracy."""

    def test_all_presets_reduce_and_preserve_pages(self, tmp_path: Path) -> None:
        src = create_image_heavy_pdf(tmp_path / "scan.pdf", num_pages=2)
        outputs: dict[CompressionPreset, int] = {}

        for preset in (
            CompressionPreset.LIGHT,
            CompressionPreset.BALANCED,
            CompressionPreset.STRONG,
            CompressionPreset.SCAN_GRAYSCALE,
        ):
            dst = tmp_path / f"compressed_{preset.value}.pdf"
            cfg = CompressionConfig(preset=preset)
            expected_dpi, expected_quality, expected_gray = cfg.resolved()

            result = compress_pdf(src, dst, cfg)

            assert result.operation == "compress_pdf"
            assert result.input_paths == (src.resolve(),)
            assert result.output_paths == (dst.resolve(),)
            assert dst.exists()

            assert REQUIRED_METRIC_KEYS.issubset(result.metrics.keys())
            size_before = result.metrics["size_before_bytes"]
            size_after = result.metrics["size_after_bytes"]
            saved = result.metrics["saved_bytes"]
            reduction = result.metrics["reduction_percent"]

            assert isinstance(size_before, int)
            assert isinstance(size_after, int)
            assert size_before == src.stat().st_size
            assert size_after == dst.stat().st_size
            assert saved == size_before - size_after
            assert reduction == round((saved / size_before) * 100, 2)
            assert result.metrics["preset"] == preset.value
            assert result.metrics["target_dpi"] == expected_dpi
            assert result.metrics["jpeg_quality"] == expected_quality
            assert result.metrics["grayscale"] is expected_gray
            assert result.metrics["images_inspected"] == 2
            assert result.metrics["images_recompressed"] == 2

            if preset in (CompressionPreset.BALANCED, CompressionPreset.STRONG):
                assert isinstance(reduction, float)
                assert reduction > 30.0
                assert result.status == OperationStatus.SUCCESS

            with pymupdf.open(dst) as doc:
                assert doc.page_count == 2

            outputs[preset] = size_after

        assert outputs[CompressionPreset.STRONG] <= outputs[CompressionPreset.LIGHT]

    def test_scan_grayscale_produces_gray_images(self, tmp_path: Path) -> None:
        src = create_image_heavy_pdf(tmp_path / "color_scan.pdf", num_pages=1)
        dst = tmp_path / "gray_scan.pdf"

        result = compress_pdf(
            src,
            dst,
            CompressionConfig(preset=CompressionPreset.SCAN_GRAYSCALE),
        )
        assert result.metrics["grayscale"] is True

        with pymupdf.open(dst) as doc:
            images = doc[0].get_images(full=True)
            assert len(images) == 1
            extracted = doc.extract_image(images[0][0])
            assert extracted["colorspace"] == 1


class TestAnnotationAndMetadataSafety:
    """Ensure annotations, comments, and widgets survive compression intact."""

    def test_preserves_annotations_and_comments(self, tmp_path: Path) -> None:
        src = create_annotated_form_pdf(tmp_path / "annotated.pdf")
        dst = tmp_path / "annotated_compressed.pdf"

        with pymupdf.open(src) as orig_doc:
            orig_annots = list(orig_doc[0].annots() or [])
            orig_contents = sorted(a.info.get("content", "") for a in orig_annots)
            orig_widgets = list(orig_doc[0].widgets() or [])

        result = compress_pdf(src, dst, CompressionConfig(preset=CompressionPreset.STRONG))
        assert dst.exists()
        assert result.output_paths == (dst.resolve(),)

        with pymupdf.open(dst) as out_doc:
            assert out_doc.page_count == 1
            out_annots = list(out_doc[0].annots() or [])
            out_contents = sorted(a.info.get("content", "") for a in out_annots)
            out_widgets = list(out_doc[0].widgets() or [])

        assert len(out_annots) == len(orig_annots)
        assert out_contents == orig_contents
        assert len(out_widgets) == len(orig_widgets)

    def test_strip_metadata_clears_title_and_author(self, tmp_path: Path) -> None:
        src = create_annotated_form_pdf(tmp_path / "meta.pdf")
        dst = tmp_path / "meta_stripped.pdf"

        compress_pdf(
            src,
            dst,
            CompressionConfig(preset=CompressionPreset.BALANCED, strip_metadata=True),
        )

        with pymupdf.open(dst) as doc:
            metadata = doc.metadata or {}
            assert not metadata.get("title")
            assert not metadata.get("author")


class TestNonDestructiveAndEdgeCases:
    """Verify non-destructive guards and error handling edge cases."""

    def test_refuses_to_overwrite_input(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "input.pdf", num_pages=1)
        with pytest.raises(UnsafeOverwriteError):
            compress_pdf(src, src, CompressionConfig(allow_overwrite=True))

    def test_refuses_existing_output_without_allow_overwrite(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "input.pdf", num_pages=1)
        dst = tmp_path / "existing.pdf"
        dst.write_bytes(b"placeholder")

        with pytest.raises(OutputExistsError):
            compress_pdf(src, dst)

        assert dst.read_bytes() == b"placeholder"

        result = compress_pdf(src, dst, CompressionConfig(allow_overwrite=True))
        assert result.output_paths == (dst.resolve(),)
        with pymupdf.open(dst) as doc:
            assert doc.page_count == 1

    def test_encrypted_pdf_requires_password(self, tmp_path: Path) -> None:
        src = create_encrypted_pdf(tmp_path / "secret.pdf", user_password="pw123")
        dst = tmp_path / "secret_out.pdf"

        with pytest.raises(EncryptedPdfError):
            compress_pdf(src, dst)
        assert not dst.exists()

        result = compress_pdf(src, dst, CompressionConfig(password="pw123"))
        assert dst.exists()
        assert result.output_paths == (dst.resolve(),)
        with pymupdf.open(dst) as doc:
            assert doc.page_count == 2

    def test_corrupted_pdf_raises(self, tmp_path: Path) -> None:
        src = create_corrupted_pdf(tmp_path / "corrupt.pdf")
        dst = tmp_path / "corrupt_out.pdf"

        with pytest.raises(CorruptedPdfError):
            compress_pdf(src, dst)
        assert not dst.exists()

    def test_missing_pdf_raises(self, tmp_path: Path) -> None:
        src = tmp_path / "does_not_exist.pdf"
        dst = tmp_path / "out.pdf"

        with pytest.raises(PdfNotFoundError):
            compress_pdf(src, dst)
        assert not dst.exists()

    def test_tiny_text_only_pdf_handles_gracefully(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "text_only.pdf", num_pages=2)
        dst = tmp_path / "text_only_out.pdf"

        result = compress_pdf(src, dst)
        assert dst.exists()
        assert result.metrics["images_inspected"] == 0
        assert result.metrics["images_recompressed"] == 0
        if result.metrics["size_after_bytes"] >= result.metrics["size_before_bytes"]:
            assert result.status == OperationStatus.WARNING
            assert len(result.warnings) >= 1
        with pymupdf.open(dst) as doc:
            assert doc.page_count == 2
