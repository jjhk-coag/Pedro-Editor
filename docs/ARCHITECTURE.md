# Architecture — Pedro-Editor

## Overview

**Pedro-Editor** is a local, offline Windows desktop application for processing, inspecting, and annotating PDF documents — with particular focus on scanned documents, image-based engineering drawings with comments, and day-to-day office workflows.

## 3-Stage Roadmap

1. **Stage 1 — Core Engine & Minimal MVP (`v0.1.x`)**
   - M1 (`v0.1.0-m1`): Repo foundation, safe atomic I/O contracts, synthetic fixtures, conversion (`PDF ↔ Images`, multi-page TIFF), DPI-aware compression preserving annotations.
   - M2 (`v0.1.0-m2`): Page extraction/deletion, noise-tolerant blank-page detection, split/merge, rotate/reorder, flattening (annotations, forms, layers).
   - M3 (`v0.1.0-m3`): Thin CLI + minimal functional PySide6 MVP UI (background worker threads) + robustness tests & Stage 1 review.
2. **Stage 2 — Interactive Viewer & Engineering Tools (`v0.2.x`)**
   - Tiled `QGraphicsView` canvas with LRU cache for smooth rendering of large scans / A1–A0 sheets.
   - Scale calibration & measurement tools (distance, polyline, polygon area in m/cm/mm) saved as PDF annotations and flattenable.
   - Built-in & custom stamps (text, PNG/SVG) with move/scale/rotate.
   - Comments/text/arrow/highlight annotations with Undo/Redo, bookmarks, permanent redaction, watermarks, page numbering.
3. **Stage 3 — Production UI & Portfolio Release (`v1.0.x`)**
   - Polished light/dark UI, drag-and-drop, keyboard shortcuts, progress reporting, unified multi-step workflows.
   - Encryption / password removal, optional offline Tesseract OCR adapter.
   - GitHub Actions CI, Nuitka native compilation + Inno Setup / MSIX Windows installer, Code Signing readiness (SignPath.io).

## Layer Separation

```text
src/pedro_editor/
├── core/   # Pure PDF & image processing engine (NO Qt/UI imports allowed)
│   ├── exceptions.py   # Domain exception hierarchy
│   ├── models.py       # Typed OperationResult & status enums
│   ├── io_utils.py     # Non-destructive checks, atomic writes, open_pdf, page ranges
│   ├── convert.py      # ConverterRegistry, PDF -> images, images/TIFF -> PDF
│   ├── compress.py     # DPI-aware JPEG/grayscale image recompression
│   ├── pages.py        # (M2) extract, delete, blank detection, rotate, reorder
│   ├── split_merge.py  # (M2) split & merge pipelines
│   └── flatten.py      # (M2) annotation/form/layer flattening
├── cli/    # (M3) Thin command-line wrapper calling only core/
└── ui/     # (M3/E2/E3) PySide6 GUI calling core/ in background workers
```

## Golden Engineering Rules

1. **Non-Destructive Atomic I/O:**
   - Every operation rejects writing directly onto any of its input files (`UnsafeOverwriteError`).
   - Existing targets require explicit `allow_overwrite=True` (`OutputExistsError` otherwise).
   - Writes go through `atomic_output_path()`, creating a suffix-preserving temporary sibling file and committing with `os.replace()` only on success.
2. **Scan-First, Annotation-Safe Processing:**
   - Compression recompresses embedded raster images selectively by effective rendered DPI without upscaling, skips images with transparency masks (`smask != 0`), avoids bloating already-small assets, and preserves PDF annotations/comments.
   - Image conversion natively expands multi-page TIFF scans and normalizes EXIF orientation.
3. **Extensible Format Pipeline:**
   - `ConverterRegistry` decouples format-pair lookup from core logic so future adapters (e.g., SVG, local Office/LibreOffice bridges for DOCX/XLSX/PPTX/ODT) plug in without rewriting callers.
4. **Offline & Windows 11 Friendly:**
   - Zero outbound network traffic or listening sockets (no Windows Firewall prompts).
   - Packaging strategy avoids PyInstaller `--onefile` self-extracting archives to minimize false-positive Defender detections.
5. **Synthetic Test Fixtures:**
   - All automated tests generate synthetic PDFs and images via `tests/fixtures/pdf_factory.py`. Real user files are never stored in Git.
