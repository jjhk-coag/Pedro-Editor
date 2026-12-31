"""Core tests for v0.3.0-m12: APPROVED PDF export fix, recolor, color replace, and rename."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from PIL import Image

from pedro_editor.core.custom_stamps import CustomStampLibrary
from pedro_editor.core.stamps import (
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    apply_stamps,
    render_stamp_image,
)
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


def test_apply_stamps_approved_renders_full_height_not_thin_line(tmp_path: Path) -> None:
    inp = create_large_format_a0_pdf(tmp_path / "in.pdf")
    out = tmp_path / "out.pdf"
    spec = StampSpec(
        kind=StampKind.PRESET,
        preset=StampPreset.APPROVED,
        placement=StampPlacement(page_number=1, x=400.0, y=400.0, width=420.0, height=160.0),
    )
    apply_stamps(inp, out, [spec])

    with pymupdf.open(out) as doc:
        page = doc[0]
        pix = page.get_pixmap(clip=pymupdf.Rect(390.0, 390.0, 830.0, 570.0), dpi=72)
        non_white_rows = [
            y
            for y in range(pix.height)
            if sum(1 for x in range(pix.width) if pix.pixel(x, y)[:3] != (255, 255, 255)) > 15
        ]
        assert non_white_rows, "Stamp rendered blank in saved PDF"
        span_h = non_white_rows[-1] - non_white_rows[0]
        assert span_h >= 120, f"Stamp looks squashed/corrupt: span_h={span_h}px"


def test_stamp_recolor_and_replace_color_preserve_alpha(tmp_path: Path) -> None:
    # Build a synthetic RGBA image with transparent border, red bar, and green bar
    img_path = tmp_path / "two_tone.png"
    src = Image.new("RGBA", (120, 60), (0, 0, 0, 0))
    for y in range(10, 50):
        for x in range(10, 60):
            src.putpixel((x, y), (220, 20, 20, 255))
        for x in range(60, 110):
            src.putpixel((x, y), (20, 180, 40, 255))
    src.save(img_path, format="PNG")

    # 1) Recolor to pure blue — border stays transparent, both bars turn bluish
    spec_recolor = StampSpec(
        kind=StampKind.IMAGE,
        image_path=img_path,
        recolor=(0.05, 0.25, 0.90),
        placement=StampPlacement(
            page_number=1, x=0.0, y=0.0, width=120.0, height=60.0, opacity=1.0
        ),
    )
    out_rc = render_stamp_image(spec_recolor, dpi=72)
    assert out_rc.getpixel((2, 2))[3] == 0
    r_left, g_left, b_left, a_left = out_rc.getpixel((30, 30))
    assert a_left == 255
    assert b_left > r_left and b_left > g_left

    # 2) Replace red -> blue, leave green untouched
    spec_rep = StampSpec(
        kind=StampKind.IMAGE,
        image_path=img_path,
        replace_from_color=(220 / 255.0, 20 / 255.0, 20 / 255.0),
        replace_to_color=(0.0, 0.2, 0.95),
        replace_tolerance=0.25,
        placement=StampPlacement(
            page_number=1, x=0.0, y=0.0, width=120.0, height=60.0, opacity=1.0
        ),
    )
    out_rp = render_stamp_image(spec_rep, dpi=72)
    assert out_rp.getpixel((2, 2))[3] == 0
    rr, rg, rb, _ = out_rp.getpixel((30, 30))
    assert rb > rr and rb > 180
    gr, gg, gb, _ = out_rp.getpixel((85, 30))
    assert gg > gr and gg > gb


def test_custom_stamp_library_rename_and_resize(tmp_path: Path) -> None:
    img_path = tmp_path / "logo.png"
    Image.new("RGBA", (100, 50), (30, 80, 160, 255)).save(img_path, format="PNG")
    lib = CustomStampLibrary(storage_dir=tmp_path / "lib")
    lib.save_stamp_from_file("Old Name", img_path)

    renamed = lib.rename_stamp("Old Name", "New Name")
    assert renamed.name == "New Name"
    assert lib.get_stamp("Old Name") is None
    assert lib.get_stamp("New Name") is not None

    resized = lib.update_stamp_size("New Name", 240.0, 96.0)
    assert resized.default_width_pt == 240.0
    assert resized.default_height_pt == 96.0
