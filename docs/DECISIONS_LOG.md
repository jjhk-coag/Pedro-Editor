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

## ADR-005: Language Policy — English Repository, Bilingual App UI (EN + PL)
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** The repository serves as an international engineering portfolio on GitHub, while the desktop application itself will be used daily by Polish engineers and office staff.
- **Decision:**
  - All repository artifacts (source code, docstrings, commits, ADRs, milestone Markdown reports, executive PDF progress reports, and README) are written strictly in **English**.
  - The GUI application (PySide6, starting in Stage 1 M3 and expanded in Stages 2–3) will be **bilingual (English & Polish)** with runtime language switching via Qt/dictionary-based i18n (`locales/`).
- **Consequences:** Consistent international portfolio presentation without sacrificing usability for Polish end users.

## ADR-006: Feature Branches, Short ID-Prefixed Commits & Test Regression Log
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** Tech Lead wants concise, traceable Git history suitable for both rapid review and regression hunting across commits.
- **Decision:**
  - Keep `main` permanently stable and green. Group related functionalities into logical **feature-pack branches** (e.g., `feat/m2-page-operations`, `feat/m2-flattening`) and merge into `main` using `--no-ff` so branch history stays readable without artificial single-file noise.
  - Prefix every commit title with a stage-scoped ID (`A001`, `A002`, ... for Stage 1; `B001`, ... for Stage 2; `C001`, ... for Stage 3) followed by a short action title (e.g., `A004 New Page Tools`, `A004 Blank Detection Fix`, `A004 Update Report PDF`), accompanied by a concise multi-line commit body describing changes.
  - Maintain a structured `test_history` log in `docs/milestones/progress_data.json` rendered as a dedicated section in `PROGRESS_REPORT.pdf`, linking each task to its tested commit hash, status (`PASS`/`FAIL`/`UNTESTED`), and a brief outcome summary.
- **Consequences:** Instant commit-level traceability for regressions and cleaner GitHub branch/PR portfolio history.

## ADR-007: Private Progress Reports Outside Git & PDF-XChange UX Architecture
- **Date:** 2026-12-28
- **Status:** Accepted
- **Context:** After manual testing of Milestone 4, the Tech Lead requested keeping personal executive progress reports outside the repository/application files and refactoring the viewer/editor UX closer to PDF-XChange Editor before implementing Milestone 5.
- **Decision:**
  - Keep only public engineering documentation (`docs/ARCHITECTURE.md`, `docs/DECISIONS_LOG.md`) in Git (and never bundle `docs/` or `reports/` into the Python wheel or Windows installer).
  - Move private milestone tracking (`PROGRESS_REPORT.pdf`, `progress_data.json`, `MILESTONE_REPORT.md`, `history/`) to `reports/milestones/`, which is excluded via `.gitignore`.
  - Introduce Milestone 4.5 (`feat/e2-ux-pdfxchange-overhaul`) prior to M5 to establish:
    - an in-memory `DocumentSession` (rotate/move/delete pages and recalculate default document scale without forcing immediate disk writes),
    - interactive `TransformableStampItem` and `SelectableMeasurementItem` canvas objects with 8-way resize handles, a separate rotate handle (`Shift` snaps rotation in 30° steps and preserves aspect ratio during resize), and double-click editing,
    - PDF-XChange-style smooth cursor-anchored `Ctrl+Wheel` zoom, freely resizable/collapsible left Properties & Thumbnails panels, collapsible bottom status bar, `QScrollArea`-wrapped batch tabs for unrestricted vertical window resizing, and drag-and-drop PDF loading.
- **Consequences:** Cleaner public GitHub repository and a solid, ergonomic editing foundation for Milestone 5 (annotations, clipboard paste, grouping, Undo/Redo, bookmarks, redaction).

## ADR-008: Dedicated Stage 3 for Iterative UI/UX Refinement & Feature Optimization
- **Date:** 2026-12-30
- **Status:** Accepted
- **Context:** Hands-on testing demonstrated that adapting the desktop UI ergonomics and optimizing individual features (zoom smoothness, brush fidelity, rich-text controls, panel docking, Undo latency, compression quality, and print/processing workflows) to production desktop expectations is the largest and most iterative part of building Pedro-Editor.
- **Decision:** Expand the 3-stage roadmap into a **4-stage roadmap**:
  - **Stage 3 (`v0.3.x`, commits `C001+`):** Dedicated *Iterative UI/UX Refinement & Feature Optimization* stage covering both the modern UI/Ribbon foundation (Task 14) and ongoing iterative UI customization and per-feature performance/ergonomics tuning (Task 15) until Tech Lead sign-off.
  - **Stage 4 (`v1.0.x`, commits `D001+`):** *Security, Optional Offline OCR & Production Release* covering PDF encryption/passwords and optional offline Tesseract OCR (Task 16), followed by Windows 11 packaging (Nuitka + Inno Setup/MSIX), CI/CD, and portfolio `README.md` (Task 17).
- **Consequences:** Gives iterative UI polish and feature optimization explicit roadmap ownership and prevents rushing installer packaging before daily-driver usability meets target standards.
