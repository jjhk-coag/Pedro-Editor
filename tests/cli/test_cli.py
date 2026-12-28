"""End-to-end tests for ``pedro_editor.cli.main`` using synthetic fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from pedro_editor.cli import main
from tests.fixtures.pdf_factory import (
    create_annotated_form_pdf,
    create_encrypted_pdf,
    create_image_heavy_pdf,
    create_multipage_pdf,
    create_noisy_blank_scan_pdf,
    create_sample_image,
)

EXPECTED_JSON_KEYS = {"operation", "status", "output_paths", "warnings", "metrics"}


def _parse_json_stdout(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert isinstance(data, dict)
    assert EXPECTED_JSON_KEYS.issubset(data.keys())
    return data


def test_compress_cli_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_image_heavy_pdf(tmp_path / "scan.pdf", num_pages=1, img_size=(1200, 1600))
    out = tmp_path / "compressed.pdf"

    code = main(
        [
            "--json",
            "compress",
            str(src),
            str(out),
            "--preset",
            "balanced",
            "--dpi",
            "120",
            "--quality",
            "65",
            "--grayscale",
            "--strip-metadata",
        ]
    )
    assert code == 0
    assert out.is_file()
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "compress_pdf"
    assert payload["output_paths"] == [str(out.resolve())]
    assert payload["status"] in {"success", "warning"}
    assert isinstance(payload["metrics"], dict)
    assert payload["metrics"]["grayscale"] is True


def test_pdf_to_images_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=3)
    out_dir = tmp_path / "images"

    code = main(
        [
            "--json",
            "pdf-to-images",
            str(src),
            str(out_dir),
            "--format",
            "png",
            "--dpi",
            "72",
            "--pages",
            "1,3",
            "--prefix",
            "page",
        ]
    )
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "pdf_to_images"
    assert payload["status"] == "success"
    assert len(payload["output_paths"]) == 2
    for p in payload["output_paths"]:
        assert Path(p).is_file()


def test_images_to_pdf_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    img1 = create_sample_image(tmp_path / "a.png", size=(400, 300), fmt="PNG")
    img2 = create_sample_image(tmp_path / "b.png", size=(400, 300), fmt="PNG")
    out = tmp_path / "combined.pdf"

    code = main(
        [
            "--json",
            "images-to-pdf",
            str(img1),
            str(img2),
            "-o",
            str(out),
            "--page-size",
            "A4",
            "--dpi",
            "150",
        ]
    )
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "images_to_pdf"
    assert payload["status"] == "success"
    with pymupdf.open(out) as doc:
        assert doc.page_count == 2


def test_extract_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=5)
    out = tmp_path / "extracted.pdf"

    code = main(["--json", "extract", str(src), str(out), "--pages", "2,4"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "extract_pages"
    with pymupdf.open(out) as doc:
        assert doc.page_count == 2


def test_delete_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=5)
    out = tmp_path / "deleted.pdf"

    code = main(["--json", "delete", str(src), str(out), "--pages", "1,5"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "delete_pages"
    with pymupdf.open(out) as doc:
        assert doc.page_count == 3


def test_remove_blanks_cli_and_warning_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = create_noisy_blank_scan_pdf(tmp_path / "noisy.pdf")
    out = tmp_path / "clean.pdf"

    code = main(["--json", "remove-blanks", str(src), str(out), "--dpi", "72"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "remove_blank_pages"
    assert payload["status"] == "success"
    assert payload["metrics"]["blank_pages_removed"] == 2
    with pymupdf.open(out) as doc:
        assert doc.page_count == 2

    # Verify WARNING status still returns 0 and prints warnings in human-readable mode.
    no_blanks = create_multipage_pdf(tmp_path / "noblanks.pdf", num_pages=2)
    out2 = tmp_path / "noblanks_out.pdf"
    code2 = main(["remove-blanks", str(no_blanks), str(out2)])
    assert code2 == 0
    text = capsys.readouterr().out
    assert "Status: warning" in text
    assert "Warnings:" in text


def test_split_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=5)
    out_dir = tmp_path / "split_out"

    code = main(
        [
            "--json",
            "split",
            str(src),
            str(out_dir),
            "--mode",
            "every_n",
            "--chunk-size",
            "2",
            "--prefix",
            "chunk",
        ]
    )
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "split_pdf"
    assert payload["metrics"]["parts_created"] == 3
    assert len(payload["output_paths"]) == 3


def test_split_ranges_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=5)
    out_dir = tmp_path / "split_ranges"

    code = main(
        [
            "--json",
            "split",
            str(src),
            str(out_dir),
            "--mode",
            "ranges",
            "--ranges",
            "1-2",
            "3-5",
        ]
    )
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["metrics"]["parts_created"] == 2


def test_merge_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = create_multipage_pdf(tmp_path / "a.pdf", num_pages=2)
    b = create_multipage_pdf(tmp_path / "b.pdf", num_pages=3)
    out = tmp_path / "merged.pdf"

    code = main(["--json", "merge", str(a), str(b), "-o", str(out)])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "merge_pdfs"
    assert payload["metrics"]["total_pages"] == 5
    with pymupdf.open(out) as doc:
        assert doc.page_count == 5


def test_rotate_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=3)
    out = tmp_path / "rotated.pdf"

    code = main(["--json", "rotate", str(src), str(out), "--angle", "90", "--pages", "1,3"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "rotate_pages"
    with pymupdf.open(out) as doc:
        assert doc[0].rotation == 90
        assert doc[1].rotation == 0
        assert doc[2].rotation == 90


def test_reorder_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=3)
    out = tmp_path / "reordered.pdf"

    code = main(["--json", "reorder", str(src), str(out), "--order", "3,1,2"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "reorder_pages"
    with pymupdf.open(out) as doc:
        assert "Page 3 of 3" in doc[0].get_text()
        assert "Page 1 of 3" in doc[1].get_text()
        assert "Page 2 of 3" in doc[2].get_text()


def test_flatten_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_annotated_form_pdf(tmp_path / "form.pdf")
    out = tmp_path / "flat.pdf"

    code = main(["--json", "flatten", str(src), str(out), "--mode", "vector"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["operation"] == "flatten_pdf"
    assert payload["metrics"]["annotations_after"] == 0
    assert payload["metrics"]["widgets_after"] == 0


def test_flatten_keep_flags_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = create_annotated_form_pdf(tmp_path / "form.pdf")
    out = tmp_path / "partial_flat.pdf"

    code = main(["--json", "flatten", str(src), str(out), "--keep-annots", "--keep-widgets"])
    assert code == 0
    payload = _parse_json_stdout(capsys)
    assert payload["metrics"]["annotations_after"] > 0
    assert payload["metrics"]["widgets_after"] > 0


def test_error_missing_file_returns_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "does_not_exist.pdf"
    out = tmp_path / "out.pdf"

    code = main(["extract", str(missing), str(out), "--pages", "1"])
    assert code == 1
    assert "Error:" in capsys.readouterr().err


def test_error_overwrite_input_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=2)

    code = main(["rotate", str(src), str(src), "--angle", "90", "--overwrite"])
    assert code == 1
    assert "Error:" in capsys.readouterr().err


@pytest.mark.parametrize("bad_order", ["", "a,b", "1,,2", "1,2,99"])
def test_error_invalid_order_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bad_order: str
) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=3)
    out = tmp_path / "out.pdf"

    code = main(["reorder", str(src), str(out), "--order", bad_order])
    assert code == 1
    assert "Error:" in capsys.readouterr().err


def test_error_encrypted_pdf_without_password_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = create_encrypted_pdf(tmp_path / "secret.pdf", user_password="pw")
    out = tmp_path / "out.pdf"

    code = main(["extract", str(src), str(out), "--pages", "1"])
    assert code == 1
    assert "Error:" in capsys.readouterr().err


def test_cli_redact_watermark_page_numbers_and_bookmarks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = create_multipage_pdf(tmp_path / "doc.pdf", num_pages=3)

    red_out = tmp_path / "redacted.pdf"
    assert main(["redact", str(src), str(red_out), "--box", "1:10,10,100,40", "--text", "X"]) == 0
    assert red_out.is_file()

    wm_out = tmp_path / "wm.pdf"
    assert main(["watermark", str(src), str(wm_out), "--text", "DRAFT", "--tiled"]) == 0
    assert wm_out.is_file()

    num_out = tmp_path / "num.pdf"
    assert (
        main(
            [
                "page-numbers",
                str(src),
                str(num_out),
                "--template",
                "Page {n}/{total}",
                "--position",
                "bottom_right",
            ]
        )
        == 0
    )
    assert num_out.is_file()

    bm_out = tmp_path / "bm.pdf"
    assert (
        main(
            [
                "bookmarks",
                str(src),
                str(bm_out),
                "--set",
                "1:Intro:1",
                "--set",
                "2:Details:2",
            ]
        )
        == 0
    )
    assert bm_out.is_file()
    capsys.readouterr()
    assert main(["--json", "bookmarks", str(bm_out)]) == 0
    out_txt = capsys.readouterr().out
    assert "Intro" in out_txt
    assert "Details" in out_txt
