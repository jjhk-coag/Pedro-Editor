"""Unit tests for the pure-Python offline CustomStampLibrary."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from PIL import Image

from pedro_editor.core.custom_stamps import CustomStampLibrary
from pedro_editor.core.exceptions import InvalidInputError, UnsupportedFormatError


def _make_sample_png(path: Path, size: tuple[int, int] = (400, 200)) -> Path:
    img = Image.new("RGBA", size, (20, 90, 180, 220))
    img.save(path, format="PNG")
    return path


def _make_sample_svg(path: Path) -> Path:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60" viewBox="0 0 120 60">'
        '<rect x="4" y="4" width="112" height="52" fill="#1E528E" rx="6"/>'
        '</svg>'
    )
    path.write_text(svg, encoding="utf-8")
    return path


def test_custom_stamp_library_has_no_qt_imports() -> None:
    module_path = (
        Path(__file__).resolve().parents[2] / "src" / "pedro_editor" / "core" / "custom_stamps.py"
    )
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("PySide6")
                assert not alias.name.startswith("Qt")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("PySide6")
            assert not node.module.startswith("Qt")


def test_save_from_png_svg_bytes_persist_and_delete(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    src_png = _make_sample_png(tmp_path / "logo.png", size=(400, 200))
    src_svg = _make_sample_svg(tmp_path / "mark.svg")

    lib = CustomStampLibrary(storage_dir=lib_dir)
    s_png = lib.save_stamp_from_file("Company Logo", src_png)
    assert s_png.name == "Company Logo"
    assert s_png.image_path.is_file()
    assert s_png.default_width_pt == pytest.approx(180.0)
    assert s_png.default_height_pt == pytest.approx(90.0)

    # Deleting source file does not break owned copy inside library
    src_png.unlink()
    assert s_png.image_path.is_file()

    s_svg = lib.save_stamp_from_file("Vector Mark", src_svg)
    assert s_svg.image_path.suffix.lower() == ".svg"
    assert s_svg.default_width_pt == pytest.approx(180.0)
    assert s_svg.default_height_pt == pytest.approx(90.0)

    raw_bytes = (tmp_path / "raw.png")
    _make_sample_png(raw_bytes, size=(80, 40))
    s_mem = lib.save_stamp_from_png_bytes(
        "From Selection",
        raw_bytes.read_bytes(),
        default_width_pt=120.0,
        default_height_pt=60.0,
    )
    assert s_mem.image_path.is_file()

    # Persistence across reload
    reloaded = CustomStampLibrary(storage_dir=lib_dir)
    names = [s.name for s in reloaded.list_stamps()]
    assert names == ["Company Logo", "Vector Mark", "From Selection"]

    # Delete removes entry and asset file
    assert reloaded.delete_stamp("Company Logo") is True
    assert reloaded.get_stamp("Company Logo") is None
    assert not s_png.image_path.exists()
    assert reloaded.delete_stamp("Does Not Exist") is False


def test_save_stamp_validation_errors(tmp_path: Path) -> None:
    lib = CustomStampLibrary(storage_dir=tmp_path / "lib")
    bad_ext = tmp_path / "note.txt"
    bad_ext.write_text("hello", encoding="utf-8")

    with pytest.raises(UnsupportedFormatError):
        lib.save_stamp_from_file("Bad Ext", bad_ext)
    with pytest.raises(InvalidInputError):
        lib.save_stamp_from_file("   ", bad_ext)
    with pytest.raises(InvalidInputError):
        lib.save_stamp_from_file("Missing", tmp_path / "missing.png")
    with pytest.raises(InvalidInputError):
        lib.save_stamp_from_png_bytes("Empty", b"", default_width_pt=50.0, default_height_pt=50.0)
