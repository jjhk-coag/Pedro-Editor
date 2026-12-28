"""Headless smoke tests for i18n, MainWindow, and CoreTaskWorker."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pedro_editor.core import OperationResult, OperationStatus, rotate_pages
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.i18n import TRANSLATIONS, tr
from pedro_editor.ui.worker import CoreTaskWorker
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    """Reuse or create a single offscreen QApplication instance for all UI tests."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_i18n_keys_parity_and_non_empty() -> None:
    """EN and PL catalogs must share identical keys and have non-empty strings."""
    assert "en" in TRANSLATIONS
    assert "pl" in TRANSLATIONS

    en_keys = set(TRANSLATIONS["en"].keys())
    pl_keys = set(TRANSLATIONS["pl"].keys())
    assert en_keys == pl_keys, f"Key mismatch: en-pl={en_keys - pl_keys}, pl-en={pl_keys - en_keys}"

    for key in en_keys:
        en_val = tr(key, "en")
        pl_val = tr(key, "pl")
        assert isinstance(en_val, str) and en_val.strip(), f"Empty EN translation for {key!r}"
        assert isinstance(pl_val, str) and pl_val.strip(), f"Empty PL translation for {key!r}"


def test_main_window_tabs_and_live_language_switch(qapp: QApplication) -> None:
    """MainWindow starts in PL with 8 tabs (Viewer at 0) and switches live to EN."""
    _ = qapp
    window = MainWindow(lang="pl")
    try:
        assert window._tabs.count() == 9
        pl_tab_labels = [window._tabs.tabText(i) for i in range(window._tabs.count())]
        assert pl_tab_labels[0] == tr("tab_viewer", "pl")
        assert pl_tab_labels[1] == tr("tab_compress", "pl")
        assert pl_tab_labels[7] == tr("tab_flatten", "pl")
        assert pl_tab_labels[8] == tr("tab_watermark", "pl")

        window.set_language("en")
        en_tab_labels = [window._tabs.tabText(i) for i in range(window._tabs.count())]
        assert en_tab_labels[0] == tr("tab_viewer", "en")
        assert en_tab_labels[1] == tr("tab_compress", "en")
        assert en_tab_labels[7] == tr("tab_flatten", "en")
        assert en_tab_labels[8] == tr("tab_watermark", "en")
        assert en_tab_labels != pl_tab_labels
        assert window.windowTitle() == tr("app_title", "en")

        # Scroll-wrapped batch tabs must not inflate minimum height
        assert window.minimumSizeHint().height() <= 600

        # Report panel starts collapsed and toggles cleanly
        assert window._report_view.isHidden() is True
        assert window._toggle_report_btn.text() == tr("report_show", "en")
        window.set_report_visible(True)
        assert window._report_view.isHidden() is False
        assert window._toggle_report_btn.text() == tr("report_hide", "en")
        window.set_report_visible(False)
        assert window._report_view.isHidden() is True
        assert window._toggle_report_btn.text() == tr("report_show", "en")

        # Retranslation updates new viewer toggle buttons
        assert window._viewer_tab._toggle_thumbs_btn.text() == tr("viewer_toggle_thumbs", "en")
        assert window._viewer_tab._toggle_props_btn.text() == tr("viewer_toggle_props", "en")
        window.set_language("pl")
        assert window._toggle_report_btn.text() == tr("report_show", "pl")
        assert window._viewer_tab._toggle_thumbs_btn.text() == tr("viewer_toggle_thumbs", "pl")
        assert window._viewer_tab._toggle_props_btn.text() == tr("viewer_toggle_props", "pl")
    finally:
        window.close()


def test_worker_emits_operation_result_on_success(tmp_path: Path) -> None:
    """CoreTaskWorker emits OperationResult via finished for a synthetic rotate_pages job."""
    src = create_multipage_pdf(tmp_path / "src.pdf", num_pages=3)
    dst = tmp_path / "rotated.pdf"

    results: list[object] = []
    errors: list[str] = []

    worker = CoreTaskWorker(lambda: rotate_pages(src, dst, 90))
    worker.signals.finished.connect(results.append)
    worker.signals.failed.connect(errors.append)
    worker.run()

    assert errors == []
    assert len(results) == 1
    result = results[0]
    assert isinstance(result, OperationResult)
    assert result.operation == "rotate_pages"
    assert result.status == OperationStatus.SUCCESS
    assert dst.is_file()


def test_worker_emits_failed_on_pdf_not_found(tmp_path: Path) -> None:
    """CoreTaskWorker catches PdfNotFoundError and emits an error message via failed."""
    missing = tmp_path / "does_not_exist.pdf"
    dst = tmp_path / "out.pdf"

    results: list[object] = []
    errors: list[str] = []

    worker = CoreTaskWorker(lambda: rotate_pages(missing, dst, 90))
    worker.signals.finished.connect(results.append)
    worker.signals.failed.connect(errors.append)
    worker.run()

    assert results == []
    assert len(errors) == 1
    assert errors[0].strip() != ""
