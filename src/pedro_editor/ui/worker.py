"""Background QThreadPool worker for running core PDF operations off the UI thread."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QRunnable, Signal

from pedro_editor.core.exceptions import PedroError
from pedro_editor.core.models import OperationResult


class TaskSignals(QObject):
    """Signals emitted by :class:`CoreTaskWorker` when a background task finishes."""

    finished = Signal(object)
    failed = Signal(str)


class CoreTaskWorker(QRunnable):
    """Execute a zero-argument callable returning :class:`OperationResult` in a worker thread."""

    def __init__(self, task: Callable[[], OperationResult]) -> None:
        super().__init__()
        self._task = task
        self.signals = TaskSignals()

    def run(self) -> None:
        """Invoke the wrapped callable and emit ``finished`` or ``failed`` safely."""
        try:
            result = self._task()
        except PedroError as exc:
            self.signals.failed.emit(str(exc))
        except Exception as exc:  # pragma: no cover - defensive guard for unexpected errors
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.finished.emit(result)
