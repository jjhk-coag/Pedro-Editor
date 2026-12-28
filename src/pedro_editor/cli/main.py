"""Thin argparse-based CLI wrapper over ``pedro_editor.core``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from pedro_editor.core import (
    VALID_ROTATION_ANGLES,
    BlankDetectionConfig,
    BookmarkEntry,
    CompressionConfig,
    CompressionPreset,
    FlattenConfig,
    FlattenMode,
    ImagesToPdfConfig,
    InvalidInputError,
    OperationResult,
    OperationStatus,
    OutputImageFormat,
    PageNumberConfig,
    PageNumberPosition,
    PdfToImagesConfig,
    PedroError,
    RedactionBox,
    RedactionConfig,
    SplitConfig,
    SplitMode,
    WatermarkConfig,
    apply_page_numbers,
    apply_redactions,
    apply_watermark,
    compress_pdf,
    delete_pages,
    extract_pages,
    flatten_pdf,
    images_to_pdf,
    merge_pdfs,
    pdf_to_images,
    read_bookmarks,
    remove_blank_pages,
    reorder_pages,
    rotate_pages,
    split_pdf,
    write_bookmarks,
)


def _parse_redact_box(spec: str, overlay_text: str | None) -> RedactionBox:
    """Parse ``'page:x,y,w,h'`` into a :class:`RedactionBox`."""
    try:
        page_str, coords_str = spec.split(":", 1)
        page_num = int(page_str.strip())
        x, y, w, h = (float(c.strip()) for c in coords_str.split(","))
    except Exception as exc:
        raise InvalidInputError(
            f"Invalid --box specification {spec!r}. Expected 'page:x,y,w,h'."
        ) from exc
    return RedactionBox(
        page_number=page_num, x=x, y=y, width=w, height=h, overlay_text=overlay_text
    )


def _parse_bookmark(spec: str) -> BookmarkEntry:
    """Parse ``'level:title:page'`` into a :class:`BookmarkEntry`."""
    try:
        level_str, rest = spec.split(":", 1)
        title, page_str = rest.rsplit(":", 1)
        level = int(level_str.strip())
        page_num = int(page_str.strip())
    except Exception as exc:
        raise InvalidInputError(
            f"Invalid --set bookmark {spec!r}. Expected 'level:title:page'."
        ) from exc
    return BookmarkEntry(level=level, title=title, page_number=page_num)


def _parse_order(spec: str) -> list[int]:
    """Parse a comma-separated list of 1-based page numbers (e.g. ``'3,1,2'``)."""
    parts = [part.strip() for part in spec.split(",")]
    if not spec.strip() or any(not part for part in parts):
        raise InvalidInputError(
            f"Invalid --order specification {spec!r}. "
            "Expected comma-separated integers like '3,1,2'."
        )
    order: list[int] = []
    for part in parts:
        try:
            order.append(int(part))
        except ValueError as exc:
            raise InvalidInputError(
                f"Invalid page number {part!r} in --order {spec!r}. "
                "Expected comma-separated integers like '3,1,2'."
            ) from exc
    return order


def _print_result(result: OperationResult, *, as_json: bool) -> None:
    """Print an ``OperationResult`` as JSON or human-readable text."""
    if as_json:
        payload = {
            "operation": result.operation,
            "status": result.status.value,
            "output_paths": [str(p) for p in result.output_paths],
            "warnings": list(result.warnings),
            "metrics": result.metrics,
        }
        print(json.dumps(payload, indent=2))
        return

    print(f"Operation: {result.operation}")
    print(f"Status: {result.status.value}")
    print(f"Outputs ({len(result.output_paths)}):")
    for out_path in result.output_paths:
        print(f"  - {out_path}")
    if result.metrics:
        print("Metrics:")
        for key, value in result.metrics.items():
            print(f"  {key}: {value}")
    if result.warnings:
        print("Warnings:")
        for warning in result.warnings:
            print(f"  - {warning}")


def _dispatch(args: argparse.Namespace) -> OperationResult:
    """Dispatch parsed CLI arguments to the corresponding core operation."""
    cmd = args.command

    if cmd == "compress":
        config = CompressionConfig(
            preset=CompressionPreset(args.preset),
            target_dpi=args.dpi,
            jpeg_quality=args.quality,
            grayscale=True if args.grayscale else None,
            strip_metadata=args.strip_metadata,
            allow_overwrite=args.overwrite,
            password=args.password,
        )
        return compress_pdf(Path(args.input), Path(args.output), config)

    if cmd == "pdf-to-images":
        config = PdfToImagesConfig(
            output_format=OutputImageFormat(args.format),
            dpi=args.dpi,
            pages=args.pages,
            jpeg_quality=args.quality,
            prefix=args.prefix,
            allow_overwrite=args.overwrite,
            password=args.password,
        )
        return pdf_to_images(Path(args.input), Path(args.output_dir), config)

    if cmd == "images-to-pdf":
        config = ImagesToPdfConfig(
            page_size=args.page_size,
            dpi=args.dpi,
            allow_overwrite=args.overwrite,
        )
        return images_to_pdf([Path(p) for p in args.inputs], Path(args.output), config)

    if cmd == "extract":
        return extract_pages(
            Path(args.input),
            Path(args.output),
            args.pages,
            allow_overwrite=args.overwrite,
            password=args.password,
        )

    if cmd == "delete":
        return delete_pages(
            Path(args.input),
            Path(args.output),
            args.pages,
            allow_overwrite=args.overwrite,
            password=args.password,
        )

    if cmd == "remove-blanks":
        config = BlankDetectionConfig(
            white_threshold=args.white_threshold,
            max_ink_ratio=args.max_ink_ratio,
            margin_ratio=args.margin_ratio,
            render_dpi=args.dpi,
            password=args.password,
        )
        return remove_blank_pages(
            Path(args.input),
            Path(args.output),
            config,
            allow_overwrite=args.overwrite,
        )

    if cmd == "split":
        config = SplitConfig(
            mode=SplitMode(args.mode),
            chunk_size=args.chunk_size,
            ranges=tuple(args.ranges or ()),
            prefix=args.prefix,
            allow_overwrite=args.overwrite,
            password=args.password,
        )
        return split_pdf(Path(args.input), Path(args.output_dir), config)

    if cmd == "merge":
        return merge_pdfs(
            [Path(p) for p in args.inputs],
            Path(args.output),
            allow_overwrite=args.overwrite,
        )

    if cmd == "rotate":
        return rotate_pages(
            Path(args.input),
            Path(args.output),
            args.angle,
            pages=args.pages,
            allow_overwrite=args.overwrite,
            password=args.password,
        )

    if cmd == "reorder":
        order = _parse_order(args.order)
        return reorder_pages(
            Path(args.input),
            Path(args.output),
            order,
            allow_overwrite=args.overwrite,
            password=args.password,
        )

    if cmd == "flatten":
        config = FlattenConfig(
            mode=FlattenMode(args.mode),
            flatten_annotations=not args.keep_annots,
            flatten_widgets=not args.keep_widgets,
            raster_dpi=args.dpi,
            allow_overwrite=args.overwrite,
            password=args.password,
        )
        return flatten_pdf(Path(args.input), Path(args.output), config)

    if cmd == "redact":
        boxes = [_parse_redact_box(b, args.text) for b in args.box]
        cfg = RedactionConfig(allow_overwrite=args.overwrite, password=args.password)
        return apply_redactions(Path(args.input), Path(args.output), boxes, cfg)

    if cmd == "watermark":
        cfg = WatermarkConfig(
            text=args.text,
            image_path=Path(args.image) if args.image else None,
            opacity=args.opacity,
            rotation=args.rotation,
            font_size=args.font_size,
            tiled=args.tiled,
            pages=args.pages,
            allow_overwrite=args.overwrite,
            password=args.password,
        )
        return apply_watermark(Path(args.input), Path(args.output), cfg)

    if cmd == "page-numbers":
        cfg = PageNumberConfig(
            template=args.template,
            position=PageNumberPosition(args.position),
            start_number=args.start,
            font_size=args.font_size,
            pages=args.pages,
            allow_overwrite=args.overwrite,
            password=args.password,
        )
        return apply_page_numbers(Path(args.input), Path(args.output), cfg)

    if cmd == "bookmarks":
        src = Path(args.input)
        if not args.set_entries:
            entries = read_bookmarks(src, password=args.password)
            return OperationResult(
                operation="read_bookmarks",
                input_paths=(src.resolve(),),
                output_paths=(),
                status=OperationStatus.SUCCESS,
                metrics={
                    "count": len(entries),
                    "bookmarks": "; ".join(
                        f"{e.level}:{e.title}:{e.page_number}" for e in entries
                    ),
                },
            )
        if not args.output:
            raise InvalidInputError("Output PDF path is required when using --set bookmarks.")
        entries = [_parse_bookmark(s) for s in args.set_entries]
        return write_bookmarks(
            src,
            Path(args.output),
            entries,
            allow_overwrite=args.overwrite,
            password=args.password,
        )

    raise InvalidInputError(f"Unknown command: {cmd!r}")


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``argparse.ArgumentParser`` for ``pedro-cli``."""
    parser = argparse.ArgumentParser(
        prog="pedro-cli",
        description="Pedro-Editor command-line PDF toolkit.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 1. compress
    p_compress = subparsers.add_parser("compress", help="Compress a PDF file.")
    p_compress.add_argument("input", help="Input PDF path.")
    p_compress.add_argument("output", help="Output PDF path.")
    p_compress.add_argument(
        "--preset",
        choices=[p.value for p in CompressionPreset],
        default=CompressionPreset.BALANCED.value,
        help="Compression preset (default: balanced).",
    )
    p_compress.add_argument("--dpi", type=int, default=None, help="Target DPI override.")
    p_compress.add_argument("--quality", type=int, default=None, help="JPEG quality override.")
    p_compress.add_argument(
        "--grayscale",
        action="store_true",
        help="Convert images to grayscale.",
    )
    p_compress.add_argument(
        "--strip-metadata",
        action="store_true",
        help="Strip PDF metadata.",
    )
    p_compress.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_compress.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 2. pdf-to-images
    p_p2i = subparsers.add_parser("pdf-to-images", help="Export PDF pages to image files.")
    p_p2i.add_argument("input", help="Input PDF path.")
    p_p2i.add_argument("output_dir", help="Output directory.")
    p_p2i.add_argument(
        "--format",
        choices=[f.value for f in OutputImageFormat],
        default=OutputImageFormat.PNG.value,
        help="Output image format (default: png).",
    )
    p_p2i.add_argument("--dpi", type=int, default=150, help="Render DPI (default: 150).")
    p_p2i.add_argument("--pages", default=None, help="1-based page range spec (e.g. '1,3-5').")
    p_p2i.add_argument("--quality", type=int, default=90, help="JPEG/WEBP quality (default: 90).")
    p_p2i.add_argument("--prefix", default=None, help="Filename prefix.")
    p_p2i.add_argument("--overwrite", action="store_true", help="Allow overwriting outputs.")
    p_p2i.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 3. images-to-pdf
    p_i2p = subparsers.add_parser("images-to-pdf", help="Assemble images into a PDF.")
    p_i2p.add_argument("inputs", nargs="+", help="Input image paths.")
    p_i2p.add_argument("-o", "--output", required=True, help="Output PDF path.")
    p_i2p.add_argument(
        "--page-size",
        choices=["auto", "A4", "A3", "Letter"],
        default="auto",
        help="Target PDF page size (default: auto).",
    )
    p_i2p.add_argument("--dpi", type=int, default=150, help="Assumed image DPI (default: 150).")
    p_i2p.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")

    # 4. extract
    p_extract = subparsers.add_parser("extract", help="Extract selected pages into a new PDF.")
    p_extract.add_argument("input", help="Input PDF path.")
    p_extract.add_argument("output", help="Output PDF path.")
    p_extract.add_argument("--pages", required=True, help="1-based page range spec (e.g. '1,3-5').")
    p_extract.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_extract.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 5. delete
    p_delete = subparsers.add_parser("delete", help="Delete selected pages from a PDF.")
    p_delete.add_argument("input", help="Input PDF path.")
    p_delete.add_argument("output", help="Output PDF path.")
    p_delete.add_argument("--pages", required=True, help="1-based page range spec (e.g. '2,4-5').")
    p_delete.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_delete.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 6. remove-blanks
    p_blanks = subparsers.add_parser("remove-blanks", help="Detect and remove blank pages.")
    p_blanks.add_argument("input", help="Input PDF path.")
    p_blanks.add_argument("output", help="Output PDF path.")
    p_blanks.add_argument(
        "--white-threshold",
        type=int,
        default=240,
        help="Grayscale white threshold 100..254 (default: 240).",
    )
    p_blanks.add_argument(
        "--max-ink-ratio",
        type=float,
        default=0.005,
        help="Maximum ink ratio 0.0..0.5 (default: 0.005).",
    )
    p_blanks.add_argument(
        "--margin-ratio",
        type=float,
        default=0.04,
        help="Edge margin crop ratio [0.0, 0.25) (default: 0.04).",
    )
    p_blanks.add_argument("--dpi", type=int, default=72, help="Analysis render DPI (default: 72).")
    p_blanks.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_blanks.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 7. split
    p_split = subparsers.add_parser("split", help="Split a PDF into multiple files.")
    p_split.add_argument("input", help="Input PDF path.")
    p_split.add_argument("output_dir", help="Output directory.")
    p_split.add_argument(
        "--mode",
        choices=[m.value for m in SplitMode],
        default=SplitMode.SINGLE_PAGES.value,
        help="Split mode (default: single_pages).",
    )
    p_split.add_argument("--chunk-size", type=int, default=None, help="Pages per chunk (every_n).")
    p_split.add_argument("--ranges", nargs="+", default=None, help="Page ranges (ranges mode).")
    p_split.add_argument("--prefix", default=None, help="Filename prefix.")
    p_split.add_argument("--overwrite", action="store_true", help="Allow overwriting outputs.")
    p_split.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 8. merge
    p_merge = subparsers.add_parser("merge", help="Merge multiple PDFs into one.")
    p_merge.add_argument("inputs", nargs="+", help="Input PDF paths.")
    p_merge.add_argument("-o", "--output", required=True, help="Output PDF path.")
    p_merge.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")

    # 9. rotate
    p_rotate = subparsers.add_parser("rotate", help="Rotate pages clockwise.")
    p_rotate.add_argument("input", help="Input PDF path.")
    p_rotate.add_argument("output", help="Output PDF path.")
    p_rotate.add_argument(
        "--angle",
        type=int,
        required=True,
        choices=sorted(VALID_ROTATION_ANGLES),
        help="Clockwise rotation angle in degrees.",
    )
    p_rotate.add_argument("--pages", default=None, help="1-based page range spec (default: all).")
    p_rotate.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_rotate.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 10. reorder
    p_reorder = subparsers.add_parser("reorder", help="Reorder PDF pages.")
    p_reorder.add_argument("input", help="Input PDF path.")
    p_reorder.add_argument("output", help="Output PDF path.")
    p_reorder.add_argument(
        "--order",
        required=True,
        help="Comma-separated 1-based page order (e.g. '3,1,2').",
    )
    p_reorder.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_reorder.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 11. flatten
    p_flatten = subparsers.add_parser("flatten", help="Flatten annotations, widgets, and layers.")
    p_flatten.add_argument("input", help="Input PDF path.")
    p_flatten.add_argument("output", help="Output PDF path.")
    p_flatten.add_argument(
        "--mode",
        choices=[m.value for m in FlattenMode],
        default=FlattenMode.VECTOR.value,
        help="Flatten mode (default: vector).",
    )
    p_flatten.add_argument(
        "--keep-annots",
        action="store_true",
        help="Keep annotations unflattened.",
    )
    p_flatten.add_argument(
        "--keep-widgets",
        action="store_true",
        help="Keep AcroForm widgets unflattened.",
    )
    p_flatten.add_argument(
        "--dpi",
        type=int,
        default=200,
        help="Raster DPI when mode is raster (default: 200).",
    )
    p_flatten.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_flatten.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 12. redact
    p_redact = subparsers.add_parser("redact", help="Permanently redact PDF regions.")
    p_redact.add_argument("input", help="Input PDF path.")
    p_redact.add_argument("output", help="Output PDF path.")
    p_redact.add_argument(
        "--box",
        action="append",
        required=True,
        help="Redaction region formatted as 'page:x,y,w,h' (repeatable).",
    )
    p_redact.add_argument("--text", default=None, help="Optional replacement overlay text.")
    p_redact.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_redact.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 13. watermark
    p_wm = subparsers.add_parser("watermark", help="Apply a text or image watermark.")
    p_wm.add_argument("input", help="Input PDF path.")
    p_wm.add_argument("output", help="Output PDF path.")
    wm_group = p_wm.add_mutually_exclusive_group(required=True)
    wm_group.add_argument("--text", default=None, help="Watermark text.")
    wm_group.add_argument("--image", default=None, help="Watermark image path.")
    p_wm.add_argument("--opacity", type=float, default=0.25, help="Opacity 0.05..1.0.")
    p_wm.add_argument("--rotation", type=float, default=45.0, help="Rotation degrees -180..180.")
    p_wm.add_argument("--font-size", type=float, default=48.0, help="Font size in points.")
    p_wm.add_argument("--tiled", action="store_true", help="Tile watermark across page.")
    p_wm.add_argument("--pages", default=None, help="1-based page range spec.")
    p_wm.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_wm.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 14. page-numbers
    p_num = subparsers.add_parser("page-numbers", help="Stamp page numbers on PDF pages.")
    p_num.add_argument("input", help="Input PDF path.")
    p_num.add_argument("output", help="Output PDF path.")
    p_num.add_argument("--template", default="Page {n} / {total}", help="Number format template.")
    p_num.add_argument(
        "--position",
        choices=[p.value for p in PageNumberPosition],
        default=PageNumberPosition.BOTTOM_CENTER.value,
        help="Placement anchor on page.",
    )
    p_num.add_argument("--start", type=int, default=1, help="Starting page number.")
    p_num.add_argument("--font-size", type=float, default=10.0, help="Font size in points.")
    p_num.add_argument("--pages", default=None, help="1-based page range spec.")
    p_num.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_num.add_argument("--password", default=None, help="Password for encrypted PDF.")

    # 15. bookmarks
    p_bm = subparsers.add_parser("bookmarks", help="List or replace PDF bookmarks (TOC).")
    p_bm.add_argument("input", help="Input PDF path.")
    p_bm.add_argument("output", nargs="?", default=None, help="Output PDF path (with --set).")
    p_bm.add_argument(
        "--set",
        dest="set_entries",
        action="append",
        default=[],
        help="Bookmark entry formatted as 'level:title:page' (repeatable).",
    )
    p_bm.add_argument("--overwrite", action="store_true", help="Allow overwriting output.")
    p_bm.add_argument("--password", default=None, help="Password for encrypted PDF.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``pedro-cli``."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = _dispatch(args)
    except PedroError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_result(result, as_json=args.json)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
