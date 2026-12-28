"""Synthetic PDF and image generators for tests (never use real user documents)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw


def _build_synthetic_drawing(width: int, height: int, *, mode: str = "RGB") -> Image.Image:
    """Create a synthetic architectural grid drawing with subtle gradient texture."""
    bg = (248, 249, 250) if mode == "RGB" else (248, 249, 250, 255)
    img = Image.new(mode, (width, height), bg)
    draw = ImageDraw.Draw(img)

    step = max(24, min(width, height) // 16)
    line_color = (180, 195, 210) if mode == "RGB" else (180, 195, 210, 255)
    for x in range(0, width, step):
        draw.line([(x, 0), (x, height)], fill=line_color, width=2)
    for y in range(0, height, step):
        draw.line([(0, y), (width, y)], fill=line_color, width=2)

    accent = (35, 78, 120) if mode == "RGB" else (35, 78, 120, 255)
    margin = step
    draw.rectangle([margin, margin, width - margin, height - margin], outline=accent, width=6)

    span_x = max(1, width - 200)
    span_y = max(1, height - 200)
    for i in range(6):
        left = (margin * (i + 2)) % span_x
        top = (margin * (i + 3)) % span_y
        box = [left, top, left + 160, top + 120]
        fill = (210 - i * 18, 225 - i * 12, 240 - i * 10)
        if mode != "RGB":
            fill = (*fill, 220)
        draw.rectangle(box, fill=fill, outline=accent, width=3)

    # Diagonal hatch lines in a title block area
    for offset in range(0, 300, 12):
        x0 = max(margin, width - 350 + offset)
        y0 = max(margin, height - 220)
        x1 = max(margin, width - 350)
        y1 = min(height - margin, height - 220 + offset)
        draw.line([(x0, y0), (x1, y1)], fill=(120, 130, 145), width=2)

    return img


def create_multipage_pdf(
    path: Path,
    num_pages: int = 5,
    *,
    blank_page_indices: tuple[int, ...] = (),
    page_size: tuple[float, float] = (595.0, 842.0),
) -> Path:
    """Generate a multi-page text PDF with optional intentionally blank pages."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        for idx in range(num_pages):
            page = doc.new_page(width=page_size[0], height=page_size[1])
            if idx not in blank_page_indices:
                page.insert_text(
                    (72, 96),
                    f"Pedro-Editor Synthetic Page {idx + 1} of {num_pages}",
                    fontsize=18,
                )
                page.draw_rect(pymupdf.Rect(60, 120, page_size[0] - 60, 130), fill=(0.2, 0.4, 0.6))
        doc.save(path)
    return path


def create_image_heavy_pdf(
    path: Path,
    num_pages: int = 2,
    *,
    img_size: tuple[int, int] = (2000, 2800),
    color_mode: str = "RGB",
) -> Path:
    """Generate a PDF containing uncompressed/BMP-like high-resolution synthetic scans."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        for idx in range(num_pages):
            img = _build_synthetic_drawing(img_size[0], img_size[1], mode=color_mode)
            if color_mode == "RGB":
                draw = ImageDraw.Draw(img)
                draw.rectangle([120, 120, 520, 240], fill=(40 + idx * 30, 80, 150))
            buf = BytesIO()
            # Embed as BMP bytes so PyMuPDF stores raw/high-bitrate raster data,
            # making DPI/JPEG compression tests reflect real scan savings.
            img.save(buf, format="BMP")
            page = doc.new_page(width=595.0, height=842.0)
            page.insert_image(page.rect, stream=buf.getvalue())
        doc.save(path)
    return path


def create_annotated_form_pdf(path: Path) -> Path:
    """Generate a scan-like PDF with text, review comments, highlight, and AcroForm widget."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = _build_synthetic_drawing(1200, 1600, mode="RGB")
    buf = BytesIO()
    img.save(buf, format="PNG")

    with pymupdf.open() as doc:
        doc.set_metadata({"title": "Synthetic Annotated Drawing", "author": "QA Bot"})
        page = doc.new_page(width=595.0, height=842.0)
        page.insert_image(page.rect, stream=buf.getvalue())
        page.insert_text((50, 50), "Floor Plan Rev B - Check beam load", fontsize=14)

        # Sticky-note comment annotation
        comment = page.add_text_annot((180, 180), "Verify reinforcement spacing at axis B-3.")
        comment.set_info(title="Site Engineer")
        comment.update()

        # Rectangle/highlight review markup
        rect_annot = page.add_rect_annot(pymupdf.Rect(100, 220, 320, 300))
        rect_annot.set_colors(stroke=(0.9, 0.1, 0.1))
        rect_annot.set_info(title="Reviewer", content="Needs revision")
        rect_annot.update()

        # AcroForm text field widget
        widget = pymupdf.Widget()
        widget.field_name = "approval_note"
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_value = "PENDING"
        widget.rect = pymupdf.Rect(50, 740, 260, 770)
        page.add_widget(widget)

        doc.save(path)
    return path


def create_large_format_a0_pdf(path: Path) -> Path:
    """Generate a single-page A0 (841 x 1189 mm) PDF with a vector engineering grid."""
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = 2383.94, 3370.39  # A0 in PDF points
    with pymupdf.open() as doc:
        page = doc.new_page(width=width, height=height)
        for x in range(0, int(width), 200):
            page.draw_line((x, 0), (x, height), color=(0.75, 0.75, 0.8), width=0.8)
        for y in range(0, int(height), 200):
            page.draw_line((0, y), (width, y), color=(0.75, 0.75, 0.8), width=0.8)
        page.draw_rect(pymupdf.Rect(100, 100, width - 100, height - 100), width=4.0)
        page.insert_text((150, 200), "A0 SYNTHETIC TECHNICAL DRAWING", fontsize=48)
        doc.save(path)
    return path


def create_encrypted_pdf(
    path: Path,
    user_password: str = "secret123",
    owner_password: str = "owner123",
) -> Path:
    """Generate a password-protected 2-page PDF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        for idx in range(2):
            page = doc.new_page()
            page.insert_text((72, 96), f"Confidential page {idx + 1}", fontsize=16)
        doc.save(
            path,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=user_password,
            owner_pw=owner_password,
        )
    return path


def create_corrupted_pdf(path: Path) -> Path:
    """Generate a file containing invalid PDF bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.7\nNOT A VALID PDF STRUCTURE\n\x00\xff\xfe")
    return path


def create_sample_image(
    path: Path,
    *,
    size: tuple[int, int] = (800, 600),
    fmt: str = "PNG",
    mode: str = "RGB",
) -> Path:
    """Generate a synthetic raster image file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = _build_synthetic_drawing(size[0], size[1], mode=mode)
    img.save(path, format=fmt)
    return path


def create_multipage_tiff(
    path: Path,
    num_frames: int = 3,
    *,
    size: tuple[int, int] = (800, 600),
) -> Path:
    """Generate a multi-page TIFF scan containing ``num_frames`` distinct pages."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames: list[Image.Image] = []
    for idx in range(num_frames):
        frame = _build_synthetic_drawing(size[0], size[1], mode="RGB")
        draw = ImageDraw.Draw(frame)
        draw.rectangle([60, 60, 260, 140], fill=(30 + idx * 50, 100, 160))
        frames.append(frame)

    frames[0].save(
        path,
        format="TIFF",
        save_all=True,
        append_images=frames[1:],
    )
    return path


def create_noisy_blank_scan_pdf(path: Path) -> Path:
    """Generate a 4-page PDF testing noise-tolerant blank-page detection.

    Pages (1-based):
      1. Normal scanned drawing with dark content (MUST KEEP).
      2. Pure white blank page (MUST DETECT as blank).
      3. Noisy blank scan: off-white paper (246), dark scanner edge shadow within outer 2%,
         and ~20 tiny dust specks (MUST DETECT as blank inside 4% margin).
      4. Blank page background with a sticky-note comment annotation (MUST KEEP).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 800, 1120
    with pymupdf.open() as doc:
        # Page 1: normal content drawing
        content_img = _build_synthetic_drawing(w, h, mode="RGB")
        buf1 = BytesIO()
        content_img.save(buf1, format="PNG")
        p1 = doc.new_page(width=595.0, height=842.0)
        p1.insert_image(p1.rect, stream=buf1.getvalue())

        # Page 2: pure white blank page
        doc.new_page(width=595.0, height=842.0)

        # Page 3: realistic noisy blank scan
        noisy = Image.new("RGB", (w, h), (246, 246, 245))
        draw = ImageDraw.Draw(noisy)
        edge_x = int(w * 0.015)
        edge_y = int(h * 0.015)
        draw.rectangle([0, 0, edge_x, h], fill=(110, 110, 110))
        draw.rectangle([w - edge_x, 0, w, h], fill=(115, 115, 115))
        draw.rectangle([0, 0, w, edge_y], fill=(120, 120, 120))
        draw.rectangle([0, h - edge_y, w, h], fill=(120, 120, 120))
        # Subtle dust specks inside the printable area
        for idx in range(20):
            dx = 100 + (idx * 31) % (w - 200)
            dy = 120 + (idx * 47) % (h - 240)
            draw.point((dx, dy), fill=(80, 80, 80))
        buf3 = BytesIO()
        noisy.save(buf3, format="PNG")
        p3 = doc.new_page(width=595.0, height=842.0)
        p3.insert_image(p3.rect, stream=buf3.getvalue())

        # Page 4: blank background with a review comment annotation
        p4 = doc.new_page(width=595.0, height=842.0)
        annot = p4.add_text_annot((180, 220), "Keep this page - engineer note.")
        annot.set_info(title="Engineer")
        annot.update()

        doc.save(path)
    return path
