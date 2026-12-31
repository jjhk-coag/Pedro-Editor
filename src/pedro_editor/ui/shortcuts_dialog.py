"""Localized keyboard shortcuts reference dialog (F1)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr


def _shortcut_rows(lang: str) -> list[tuple[str, str]]:
    """Return localized ``(key_combo, description)`` rows."""
    return [
        ("Ctrl + O", tr("sc_open", lang)),
        ("Ctrl + S", tr("sc_save", lang)),
        ("F1", tr("sc_help", lang)),
        ("Ctrl + Z / Ctrl + Y", tr("sc_undo_redo", lang)),
        ("Ctrl + C / Ctrl + V", tr("sc_copy_paste", lang)),
        ("Ctrl + D", tr("sc_duplicate", lang)),
        ("Ctrl + G / Ctrl + Shift + G", tr("sc_group", lang)),
        ("Ctrl + L", tr("sc_lock", lang)),
        ("Delete / Backspace", tr("sc_delete", lang)),
        ("Esc", tr("sc_escape", lang)),
        ("Ctrl + Wheel", tr("sc_zoom", lang)),
        ("Ctrl + 0 / Ctrl + 1", tr("sc_fit", lang)),
        ("Ctrl + Drag", tr("sc_grid_snap", lang)),
        ("Shift + Drag", tr("sc_edge_snap", lang)),
        ("Shift + Rotate", tr("sc_rot_snap", lang)),
        ("Ctrl + Rotate", tr("sc_rot_snap_global", lang)),
        ("V / H", tr("sc_mode_nav", lang)),
        ("D / P / A", tr("sc_mode_measure", lang)),
        ("S / T / M / R", tr("sc_mode_annotate", lang)),
    ]


class ShortcutsDialog(QDialog):
    """Compact modal cheat-sheet displaying Pedro-Editor keyboard shortcuts."""

    def __init__(self, lang: str = DEFAULT_LANGUAGE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self.setWindowTitle(tr("shortcuts_dialog_title", self._lang))
        self.resize(520, 460)

        layout = QVBoxLayout(self)
        self._table = QTableWidget(self)
        self._table.setColumnCount(2)
        self._table.setHorizontalHeaderLabels(
            [tr("shortcuts_col_key", self._lang), tr("shortcuts_col_action", self._lang)]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        rows = _shortcut_rows(self._lang)
        self._table.setRowCount(len(rows))
        for r_idx, (combo, desc) in enumerate(rows):
            self._table.setItem(r_idx, 0, QTableWidgetItem(combo))
            self._table.setItem(r_idx, 1, QTableWidgetItem(desc))
        layout.addWidget(self._table, stretch=1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
