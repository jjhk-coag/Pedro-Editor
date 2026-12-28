"""Tests for the core stamp rendering and PDF application engine."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageChops, ImageDraw

from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidInputError,
    InvalidPageRangeError,
    OutputExistsError,
    UnsafeOverwriteError,
    UnsupportedFormatError,
)
from pedro_editor.core.flatten import FlattenConfig, FlattenMode, flatten_pdf
from pedro_editor.core.stamps import (
    SUPPORTED_STAMP_IMAGE_EXTENSIONS,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    apply_stamps,
    get_preset_stamp_color,
    get_preset_stamp_text,
    render_stamp_image,
)
from tests.fixtures.pdf_factory import (
    create_corrupted_pdf,
    create_encrypted_pdf,
    create_multipage_pdf,
)


def _create_transparent_png(path: Path, size: tuple[int, int] = (240, 120)) -> Path:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([10, 10, size[0] - 10, size[1] - 10], fill=(20, 90, 200, 220))
    draw.rectangle([70, 35, size[0] - 70, size[1] - 35], fill=(255, 220, 0, 255))
    img.save(path, format="PNG")
    return path


def _create_synthetic_svg(path: Path) -> Path:
    svg_content = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="100" viewBox="0 0 240 100">'
        '<rect x="4" y="4" width="232" height="92" rx="12" ry="12" '
        'fill="none" stroke="#c81e1e" stroke-width="6"/>'
        '<circle cx="48" cy="50" r="24" fill="#1e40af"/>'
        '<rect x="92" y="34" width="120" height="32" fill="#166534"/>'
        "</svg>"
    )
    path.write_text(svg_content, encoding="utf-8")
    return path


def _render_page_rgb(pdf_path: Path, page_index: int = 0, dpi: int = 120) -> Image.Image:
    with pymupdf.open(pdf_path) as doc:
        pix = doc[page_index].get_pixmap(dpi=dpi, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _mean_abs_diff(img_a: Image.Image, img_b: Image.Image) -> float:
    assert img_a.size == img_b.size
    diff = ImageChops.difference(img_a.convert("RGB"), img_b.convert("RGB"))
    raw = diff.tobytes()
    return sum(raw) / len(raw)


def _count_nonwhite_pixels(img: Image.Image, threshold: int = 240) -> int:
    rgb = img.convert("RGB")
    raw = rgb.tobytes()
    count = 0
    for i in range(0, len(raw), 3):
        if raw[i] < threshold or raw[i + 1] < threshold or raw[i + 2] < threshold:
            count += 1
    return count


class TestPresetsAndHelpers:
    @pytest.mark.parametrize(
        ("preset", "expected_pl", "expected_en", "expected_rgb"),
        [
            (StampPreset.APPROVED, "ZATWIERDZONO", "APPROVED", (0.10, 0.52, 0.22)),
            (
                StampPreset.FOR_CONSTRUCTION,
                "DO REALIZACJI",
                "FOR CONSTRUCTION",
                (0.09, 0.32, 0.65),
            ),
            (
                StampPreset.CERTIFIED_COPY,
                "ZGODNE Z ORYGINAŁEM",
                "CERTIFIED COPY",
                (0.18, 0.24, 0.45),
            ),
            (StampPreset.FOR_REVIEW, "DO WERYFIKACJI", "FOR REVIEW", (0.80, 0.42, 0.05)),
            (StampPreset.REJECTED, "ODRZUCONO", "REJECTED", (0.76, 0.12, 0.14)),
            (StampPreset.AS_BUILT, "POWYKONAWCZE", "AS-BUILT", (0.42, 0.18, 0.58)),
        ],
    )
    def test_all_presets_text_color_and_render(
        self,
        preset: StampPreset,
        expected_pl: str,
        expected_en: str,
        expected_rgb: tuple[float, float, float],
    ) -> None:
        assert get_preset_stamp_text(preset, "pl") == expected_pl
        assert get_preset_stamp_text(preset, "en") == expected_en
        assert get_preset_stamp_color(preset) == expected_rgb

        placement = StampPlacement(page_number=1, x=40, y=40, width=180, height=70)
        for lang in ("pl", "en"):
            spec = StampSpec(
                kind=StampKind.PRESET,
                placement=placement,
                preset=preset,
                lang=lang,
                date_str="2026-12-28",
                signer="inż. Łukasz Żółć",
                subtitle="Projekt Wykonawczy",
            )
            img = render_stamp_image(spec, dpi=150)
            assert img.mode == "RGBA"
            assert img.size[0] > 100 and img.size[1] > 50
            # Stamp should have visible ink pixels (not blank transparent image).
            alpha_extrema = img.getchannel("A").getextrema()
            assert alpha_extrema[1] > 0

    def test_supported_extensions_include_svg_and_rasters(self) -> None:
        for ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".svg"):
            assert ext in SUPPORTED_STAMP_IMAGE_EXTENSIONS


class TestRenderStampImage:
    def test_polish_diacritics_date_and_signer(self) -> None:
        placement = StampPlacement(page_number=1, x=50, y=50, width=220, height=85, opacity=1.0)
        spec_with_meta = StampSpec(
            kind=StampKind.PRESET,
            placement=placement,
            preset=StampPreset.CERTIFIED_COPY,
            lang="pl",
            include_date=True,
            date_str="2026-12-28",
            signer="inż. Łukasz Żółć",
        )
        spec_no_meta = StampSpec(
            kind=StampKind.PRESET,
            placement=placement,
            preset=StampPreset.CERTIFIED_COPY,
            lang="pl",
            include_date=False,
        )
        img_with = render_stamp_image(spec_with_meta, dpi=180)
        img_without = render_stamp_image(spec_no_meta, dpi=180)
        assert img_with.size == img_without.size
        assert _mean_abs_diff(img_with, img_without) > 1.0

    def test_custom_text_stamp(self) -> None:
        spec = StampSpec(
            kind=StampKind.TEXT,
            placement=StampPlacement(page_number=1, x=20, y=20, width=200, height=70),
            text="ĄĆĘŁŃÓŚŹŻ - TEST",
            color=(0.6, 0.1, 0.2),
            include_date=True,
            date_str="2026-12-28",
        )
        img = render_stamp_image(spec, dpi=150)
        assert img.mode == "RGBA"
        assert img.getchannel("A").getextrema()[1] > 0

    def test_custom_png_stamp_preserves_alpha(self, tmp_path: Path) -> None:
        png_path = _create_transparent_png(tmp_path / "logo.png")
        spec = StampSpec(
            kind=StampKind.IMAGE,
            placement=StampPlacement(page_number=1, x=20, y=20, width=160, height=160, opacity=1.0),
            image_path=png_path,
        )
        img = render_stamp_image(spec, dpi=144)
        assert img.mode == "RGBA"
        # Corners outside ellipse must remain transparent.
        assert img.getpixel((0, 0))[3] == 0
        # Center rectangle should be opaque yellow.
        cx, cy = img.width // 2, img.height // 2
        r, g, b, a = img.getpixel((cx, cy))
        assert a > 200
        assert r > 200 and g > 180 and b < 50

    def test_custom_svg_stamp_native_pymupdf(self, tmp_path: Path) -> None:
        svg_path = _create_synthetic_svg(tmp_path / "stamp.svg")
        spec = StampSpec(
            kind=StampKind.IMAGE,
            placement=StampPlacement(page_number=1, x=20, y=20, width=180, height=90, opacity=0.9),
            image_path=svg_path,
        )
        img = render_stamp_image(spec, dpi=144)
        assert img.mode == "RGBA"
        assert img.width > 100 and img.height > 50
        alpha = img.getchannel("A")
        assert alpha.getextrema()[1] > 150
        # Aspect ratio 240:100 preserved inside 180:90 box.
        aspect = img.width / img.height
        assert 2.2 <= aspect <= 2.6

    @pytest.mark.parametrize("rotation", [-25.0, 90.0, 180.0])
    def test_rotation_expands_canvas(self, rotation: float) -> None:
        base_spec = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(page_number=1, x=50, y=50, width=160, height=60, rotation=0.0),
            preset=StampPreset.APPROVED,
        )
        rot_spec = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(
                page_number=1, x=50, y=50, width=160, height=60, rotation=rotation
            ),
            preset=StampPreset.APPROVED,
        )
        base_img = render_stamp_image(base_spec, dpi=144)
        rot_img = render_stamp_image(rot_spec, dpi=144)
        if rotation == 90.0:
            assert abs(rot_img.width - base_img.height) <= 2
            assert abs(rot_img.height - base_img.width) <= 2
        elif rotation == -25.0:
            assert rot_img.width > base_img.width
            assert rot_img.height > base_img.height
        else:
            assert rot_img.size == base_img.size
            assert _mean_abs_diff(base_img, rot_img) > 0.5

    def test_opacity_scaling(self) -> None:
        spec_full = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(page_number=1, x=50, y=50, width=160, height=60, opacity=1.0),
            preset=StampPreset.REJECTED,
        )
        spec_dim = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(page_number=1, x=50, y=50, width=160, height=60, opacity=0.4),
            preset=StampPreset.REJECTED,
        )
        img_full = render_stamp_image(spec_full, dpi=120)
        img_dim = render_stamp_image(spec_dim, dpi=120)
        max_full = img_full.getchannel("A").getextrema()[1]
        max_dim = img_dim.getchannel("A").getextrema()[1]
        assert max_full == 255
        assert 95 <= max_dim <= 110


class TestApplyStamps:
    def test_annotation_stamp_custom_appearance_and_vector_flatten(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=2)
        stamped = tmp_path / "stamped.pdf"
        default_stamped = tmp_path / "default_stamped.pdf"
        flattened = tmp_path / "flattened.pdf"

        placement = StampPlacement(
            page_number=1,
            x=120,
            y=260,
            width=220,
            height=90,
            rotation=-18.0,
            opacity=0.88,
        )
        spec = StampSpec(
            kind=StampKind.PRESET,
            placement=placement,
            preset=StampPreset.CERTIFIED_COPY,
            lang="pl",
            date_str="2026-12-28",
            signer="inż. Łukasz Żółć",
            as_annotation=True,
            author="Test Engineer",
        )
        result = apply_stamps(src, stamped, [spec])

        assert result.operation == "apply_stamps"
        assert result.metrics == {
            "stamps_applied": 1,
            "annotations_added": 1,
            "direct_stamps_added": 0,
            "pages_modified": 1,
        }

        # Verify real PDF_ANNOT_STAMP annotation exists.
        with pymupdf.open(stamped) as doc:
            page = doc[0]
            annots = list(page.annots() or [])
            assert len(annots) == 1
            annot = annots[0]
            assert annot.type[0] == pymupdf.PDF_ANNOT_STAMP
            assert annot.info.get("title") == "Test Engineer"
            assert "ZGODNE Z ORYGINAŁEM" in annot.info.get("content", "")
            annot_rect = annot.rect

        # Compare against PyMuPDF's built-in default stamp=0 at the same rect.
        with pymupdf.open(src) as doc:
            doc[0].add_stamp_annot(annot_rect, stamp=0)
            doc.save(default_stamped)

        custom_render = _render_page_rgb(stamped, 0, dpi=120)
        default_render = _render_page_rgb(default_stamped, 0, dpi=120)
        crop_box = (
            int(annot_rect.x0 * 120 / 72),
            int(annot_rect.y0 * 120 / 72),
            int(annot_rect.x1 * 120 / 72),
            int(annot_rect.y1 * 120 / 72),
        )
        custom_crop = custom_render.crop(crop_box)
        default_crop = default_render.crop(crop_box)
        assert _mean_abs_diff(custom_crop, default_crop) > 8.0

        # Flatten with VECTOR mode and verify annotation is removed while pixels survive.
        flat_res = flatten_pdf(stamped, flattened, FlattenConfig(mode=FlattenMode.VECTOR))
        assert flat_res.metrics["annotations_before"] == 1
        assert flat_res.metrics["annotations_after"] == 0

        flat_render = _render_page_rgb(flattened, 0, dpi=120)
        flat_crop = flat_render.crop(crop_box)
        assert _count_nonwhite_pixels(flat_crop) > 100
        # Flattened pixels should closely match the pre-flatten custom stamp rendering.
        assert _mean_abs_diff(custom_crop, flat_crop) < 3.0

    def test_direct_embed_stamp_no_annotation(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=1, blank_page_indices=(0,))
        out = tmp_path / "direct.pdf"
        svg_path = _create_synthetic_svg(tmp_path / "badge.svg")

        spec = StampSpec(
            kind=StampKind.IMAGE,
            placement=StampPlacement(page_number=1, x=100, y=150, width=200, height=90),
            image_path=svg_path,
            as_annotation=False,
        )
        result = apply_stamps(src, out, [spec])
        assert result.metrics["annotations_added"] == 0
        assert result.metrics["direct_stamps_added"] == 1

        with pymupdf.open(out) as doc:
            assert list(doc[0].annots() or []) == []

        rendered = _render_page_rgb(out, 0, dpi=100)
        assert _count_nonwhite_pixels(rendered) > 500


class TestValidationAndErrors:
    def test_empty_stamps_raises(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=1)
        with pytest.raises(InvalidInputError):
            apply_stamps(src, tmp_path / "out.pdf", [])

    def test_missing_image_file_raises(self, tmp_path: Path) -> None:
        spec = StampSpec(
            kind=StampKind.IMAGE,
            placement=StampPlacement(page_number=1, x=10, y=10, width=100, height=50),
            image_path=tmp_path / "does_not_exist.png",
        )
        with pytest.raises(InvalidInputError):
            render_stamp_image(spec)

    def test_unsupported_image_extension_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "stamp.xyz"
        bad.write_bytes(b"not an image")
        spec = StampSpec(
            kind=StampKind.IMAGE,
            placement=StampPlacement(page_number=1, x=10, y=10, width=100, height=50),
            image_path=bad,
        )
        with pytest.raises(UnsupportedFormatError):
            render_stamp_image(spec)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"page_number": 0, "x": 0, "y": 0, "width": 100, "height": 50},
            {"page_number": True, "x": 0, "y": 0, "width": 100, "height": 50},
            {"page_number": 1, "x": float("nan"), "y": 0, "width": 100, "height": 50},
            {"page_number": 1, "x": 0, "y": float("inf"), "width": 100, "height": 50},
            {"page_number": 1, "x": 0, "y": 0, "width": 0, "height": 50},
            {"page_number": 1, "x": 0, "y": 0, "width": 100, "height": -10},
            {"page_number": 1, "x": 0, "y": 0, "width": 100, "height": 50, "opacity": 0.01},
            {"page_number": 1, "x": 0, "y": 0, "width": 100, "height": 50, "opacity": 1.2},
            {"page_number": 1, "x": 0, "y": 0, "width": 100, "height": 50, "opacity": True},
        ],
    )
    def test_invalid_placement_raises(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(InvalidInputError):
            StampPlacement(**kwargs)  # type: ignore[arg-type]

    def test_invalid_spec_combinations(self) -> None:
        placement = StampPlacement(page_number=1, x=0, y=0, width=100, height=50)
        with pytest.raises(InvalidInputError):
            StampSpec(kind=StampKind.PRESET, placement=placement)
        with pytest.raises(InvalidInputError):
            StampSpec(kind=StampKind.TEXT, placement=placement, text="   ")
        with pytest.raises(InvalidInputError):
            StampSpec(kind=StampKind.IMAGE, placement=placement)
        with pytest.raises(InvalidInputError):
            StampSpec(
                kind=StampKind.TEXT,
                placement=placement,
                text="OK",
                color=(1.5, 0.0, 0.0),
            )

    def test_page_number_out_of_bounds_raises(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=2)
        spec = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(page_number=3, x=10, y=10, width=100, height=50),
            preset=StampPreset.APPROVED,
        )
        with pytest.raises(InvalidPageRangeError):
            apply_stamps(src, tmp_path / "out.pdf", [spec])

    def test_overwrite_protection(self, tmp_path: Path) -> None:
        src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=1)
        existing = create_multipage_pdf(tmp_path / "existing.pdf", num_pages=1)
        spec = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(page_number=1, x=10, y=10, width=100, height=50),
            preset=StampPreset.APPROVED,
        )
        with pytest.raises(UnsafeOverwriteError):
            apply_stamps(src, src, [spec], allow_overwrite=True)
        with pytest.raises(OutputExistsError):
            apply_stamps(src, existing, [spec], allow_overwrite=False)

    def test_encrypted_and_corrupted_pdf(self, tmp_path: Path) -> None:
        encrypted = create_encrypted_pdf(tmp_path / "enc.pdf", user_password="pw1")
        corrupted = create_corrupted_pdf(tmp_path / "bad.pdf")
        spec = StampSpec(
            kind=StampKind.PRESET,
            placement=StampPlacement(page_number=1, x=20, y=20, width=120, height=50),
            preset=StampPreset.FOR_REVIEW,
        )
        with pytest.raises(EncryptedPdfError):
            apply_stamps(encrypted, tmp_path / "enc_out.pdf", [spec])

        res = apply_stamps(encrypted, tmp_path / "enc_out.pdf", [spec], password="pw1")
        assert res.metrics["stamps_applied"] == 1

        with pytest.raises(CorruptedPdfError):
            apply_stamps(corrupted, tmp_path / "bad_out.pdf", [spec])
