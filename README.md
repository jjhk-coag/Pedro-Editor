# Pedro-Editor

Free, offline Windows PDF editor designed for construction engineers and office workflows — combining practical PDF batch tools with technical viewing, measurement, and stamping capabilities.

> **Status:** Stage 1 — Core Engine & MVP (`v0.1.0`, Milestone 1 in progress)

## Key Principles

- **100% Offline:** Confidential project documents never leave your machine (no cloud uploads, no network listeners).
- **Non-Destructive by Default:** Original files are never silently overwritten; outputs are written atomically to sibling temp files and committed safely.
- **Engine / UI Separation:** All PDF operations live in `pedro_editor.core` with zero GUI dependencies and full automated test coverage.
- **Synthetic Test Data Only:** Repository tests generate synthetic PDFs and images on the fly; real user documents are never committed.

## Development Setup

Requirements: **Python 3.13+** and **[uv](https://docs.astral.sh/uv/)**.

```powershell
# Install dependencies (core + dev)
uv sync

# Run tests
uv run pytest -v

# Run linter
uv run ruff check src tests
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Architecture Decision Log](docs/DECISIONS_LOG.md)
- [Live Milestone Report](docs/milestones/MILESTONE_REPORT.md)

## License

Licensed under the [GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later)](LICENSE).
