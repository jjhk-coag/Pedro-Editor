# Architecture Decisions Log (ADR)

## ADR-001: Core Stack & License — Python 3.13 + PySide6 + PyMuPDF + pikepdf + Pillow (AGPL-3.0)
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** The application must reliably handle scanned PDFs, image-heavy drawings with comments/annotations, flattening, and future interactive A1/A0 viewing on Windows 11 with at least 2+ years of active security support.
- **Decision:** Use **Python 3.13** (security support until Oct 2029), **PySide6 (Qt 6)** for GUI, **PyMuPDF** (MuPDF C engine), **pikepdf** (QPDF C++ engine), and **Pillow** for image processing. Manage dependencies with **uv**. License the repository under **AGPL-3.0-or-later**.
- **Consequences:** Fastest path to reliable flattening, annotation handling, and DPI-aware compression. Source code remains open under AGPL-3.0.

## ADR-002: Non-Destructive Processing & Suffix-Preserving Atomic Writes
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** Engineers process irreplaceable construction and office PDFs. Partial writes or silent overwrites cause unacceptable data loss.
- **Decision:** Enforce `ensure_safe_output_path()` (never overwrite inputs; require explicit `allow_overwrite=True` for existing targets) and `atomic_output_path()` (create a temp sibling preserving the original file suffix so Pillow/PyMuPDF detect format properly, then `os.replace()` on success and unlink on error).
- **Consequences:** Slight temporary disk overhead during writes, guaranteed safety against corrupted partial outputs.

## ADR-003: Windows 11 Safety & Packaging Strategy
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** Tech Lead requires safe Windows 11 behavior without Firewall blocks and minimal Defender/SmartScreen friction.
- **Decision:**
  - Keep runtime 100% offline (zero sockets/network calls) → Windows Firewall never triggers.
  - In Stage 3, compile with **Nuitka** and package with **Inno Setup / MSIX** instead of PyInstaller `--onefile` (which frequently triggers antivirus false positives due to `%TEMP%` self-extraction).
  - Prepare the open-source GitHub release pipeline for free **SignPath.io** Code Signing to eliminate SmartScreen warnings on third-party machines.
- **Consequences:** Slightly longer CI release build time in Stage 3 in exchange for cleaner Windows trust posture.

## ADR-004: Scan-First Architecture & Extensible `ConverterRegistry`
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** Typical user workloads are scanned documents and image-based PDF drawings containing review comments/annotations, plus potential future support for non-PDF formats and offline OCR.
- **Decision:**
  - Build `ConverterRegistry` to decouple format conversion handlers (built-in offline support for `PDF`, `PNG`, `JPG/JPEG`, multi-page `TIFF`, `BMP`, `WEBP` in Stage 1; pluggable adapters for Office/LibreOffice docs later).
  - Design compression around effective rendered DPI, smart non-bloat replacement, `smask` skipping, optional grayscale scan mode, and strict preservation of comments/annotations.
  - Plan Stage 2 blank-page detection to tolerate scanner noise/margins.
- **Consequences:** Clean extension points without prematurely pulling in heavy dependencies (LibreOffice, Tesseract).
