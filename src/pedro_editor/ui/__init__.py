"""Minimal bilingual (EN/PL) PySide6 desktop UI for Pedro-Editor MVP."""

from pedro_editor.ui.app import MainWindow, main
from pedro_editor.ui.i18n import TRANSLATIONS, tr
from pedro_editor.ui.worker import CoreTaskWorker, TaskSignals

__all__ = [
    "TRANSLATIONS",
    "CoreTaskWorker",
    "MainWindow",
    "TaskSignals",
    "main",
    "tr",
]
