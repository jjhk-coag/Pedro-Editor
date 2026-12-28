# Milestone Report — Pedro-Editor

> Live project dashboard. Immutable historical snapshots are stored in `docs/milestones/history/`.

- **Current Stage:** Stage 2 — In Progress (`v0.2.0-m4`, M4 COMPLETE → Ready for **M5**)
- **Current Version:** `v0.2.0-m4` *(Milestone 4 COMPLETE)*
- **Last Updated:** 2026-12-28
- **Executive PDF Report:** [`PROGRESS_REPORT.pdf`](PROGRESS_REPORT.pdf) *(source: [`progress_data.json`](progress_data.json))*

## Stage Progress

| Stage | Scope | Status |
| :--- | :--- | :--- |
| **Stage 1** | Core PDF Engine + CLI + Minimal Bilingual MVP UI | **COMPLETE ✅** (M1, M2, M3) |
| **Stage 2** | Viewer (A1/A0 tiled canvas), Measurements, Stamps, Annotations | **IN PROGRESS** (M4 ✅, M5 Next) |
| **Stage 3** | Polished UI, Security, Optional OCR, `.exe` Installer & Portfolio Release | Planned |

## Task Board

| ID | Task | Status | Model | Verification | Commit |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `E1-T01` | Repo init, config, docs, core contracts & synthetic fixtures | DONE | Coordinator | 26 passed, ruff clean | `6d62798` |
| `E1-T02` | Conversion engine (`PDF ↔ Images`, multi-page TIFF, `ConverterRegistry`) | DONE | Subagent (`pdf-engineer`) | 29 passed, ruff clean | `647941b` |
| `E1-T03` | Compression engine (DPI-aware, scan grayscale, annotation-safe) | DONE | Subagent (`pdf-engineer`) | 23 passed, ruff clean | `89151e7` |
| `A004` | Extract / delete pages + noise-tolerant blank-page detection | DONE | Subagent (`pdf-engineer`) | 32 passed, ruff clean | `98c43c8` |
| `A005` | Split (single / every N / ranges) & merge PDFs | DONE | Subagent (`pdf-engineer`) | 17 passed, ruff clean | `a2280a4` |
| `A006` | Rotate (90°/180°/270°) & reorder pages | DONE | Subagent (`pdf-engineer`) | 35 passed, ruff clean | `8e86c38` |
| `A007` | PDF flattening (vector `bake` + OCG strip + raster mode) | DONE | Subagent (`pdf-engineer`) | 15 passed, ruff clean | `eebf260` |
| `A008` | Thin CLI wrapper (`pedro-cli`, 11 subcommands, `--json`) | DONE | Subagent (`pdf-engineer`) | 20 passed, ruff clean | `cd42404` |
| `A009` | Bilingual EN/PL PySide6 MVP UI (`pedro-editor`, 7 tabs, async worker) | DONE | Subagent (`pdf-engineer`) | 4 passed, ruff clean | `6fcee01` |
| `B001` | Core measurement engine (scale calibration, distance/polyline/area, PDF annot) | DONE | Subagent (`pdf-engineer`) | 43 passed, ruff clean | `1d1a9d5` |
| `B002` | Core stamp engine (6 PL/EN presets, text/PNG/SVG, custom `/AP /N`) | DONE | Subagent (`pdf-engineer`) | 33 passed, ruff clean | `f7f2e9c` |
| `B003` | Interactive A1/A0 viewer (LRU tile cache, thumbnails, live overlays, Tab 0) | DONE | Subagent (`pdf-engineer`) | 7 UI passed, ruff clean | `f994052` |

**Total Verified Suite:** `280 passed in 9.10s` | `ruff check`: `All checks passed!`

## Next Milestone (Stage 2 — M5 `feat/e2-annotations-redaction`)

- Basic annotations & comments (`text`, `arrow`, `highlight`) + `QUndoStack` Undo/Redo
- Bookmarks (TOC), permanent redaction, and watermarks / page numbers

## Active Risks & Decisions

- Decisions log: [`docs/DECISIONS_LOG.md`](../DECISIONS_LOG.md) (`ADR-001` through `ADR-006`)
- Architecture overview: [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md)
- Graphify MCP ready for `jjhk-coag/Pedro-Editor` (re-indexes after GitHub Push).

## Version History Index

| Version | Milestone | Date | Snapshot | Summary |
| :--- | :--- | :--- | :--- | :--- |
| `v0.1.0-m1` | M1 | 2026-12-28 | [`v0.1.0_M1_2026-12-28.md`](history/v0.1.0_M1_2026-12-28.md) / [`PDF`](history/PROGRESS_REPORT_v0.1.0_M1_2026-12-28.pdf) | Core foundation, atomic I/O, synthetic fixtures, `PDF ↔ Images` (multi-page TIFF), DPI-aware annotation-safe compression (78 tests green). |
| `v0.1.0-m2` | M2 | 2026-12-28 | [`v0.1.0_M2_2026-12-28.md`](history/v0.1.0_M2_2026-12-28.md) / [`PDF`](history/PROGRESS_REPORT_v0.1.0_M2_2026-12-28.pdf) | Feature-pack branches merged via `--no-ff`: extract/delete/blank detection, split/merge, rotate/reorder, vector & raster flattening (177 tests green). |
| `v0.1.0-m3` | M3 | 2026-12-28 | [`v0.1.0_M3_2026-12-28.md`](history/v0.1.0_M3_2026-12-28.md) / [`PDF`](history/PROGRESS_REPORT_v0.1.0_M3_2026-12-28.pdf) | Stage 1 Complete: thin CLI (`pedro-cli`, 11 commands) + bilingual PL/EN PySide6 MVP UI (`pedro-editor`, 7 tabs, background workers; 201 tests green). |
| `v0.2.0-m4` | M4 | 2026-12-28 | [`v0.2.0_M4_2026-12-28.md`](history/v0.2.0_M4_2026-12-28.md) / [`PDF`](history/PROGRESS_REPORT_v0.2.0_M4_2026-12-28.pdf) | Stage 2 M4: Interactive A1/A0 tiled LRU viewer, scale calibration & measurement engine, PL/EN + PNG/SVG stamp engine with custom `/AP /N` (280 tests green). |
