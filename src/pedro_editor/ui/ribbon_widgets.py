"""Reusable Office / PDF-XChange style Ribbon group widgets and button helpers."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWidgets import (
    QLabel as _QLabel,
)


class RibbonGroup(QWidget):
    """Named Ribbon group with bottom-centered caption and subtle right vertical divider."""

    def __init__(
        self,
        title: str = "",
        *,
        show_separator: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(5, 2, 5, 1)
        body_layout.setSpacing(1)

        self._content_host = QWidget()
        self._title_lbl = _QLabel(title)
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_lbl.setProperty("ribbonGroupTitle", True)

        body_layout.addWidget(self._content_host, stretch=1)
        body_layout.addWidget(self._title_lbl)
        outer.addWidget(body)

        if show_separator:
            sep = QFrame()
            sep.setFrameShape(QFrame.Shape.VLine)
            sep.setProperty("separator", True)
            outer.addWidget(sep)

    def set_content_layout(self, layout: QLayout) -> None:
        """Install ``layout`` inside the group's content area."""
        layout.setContentsMargins(0, 0, 0, 0)
        self._content_host.setLayout(layout)

    def set_title(self, title: str) -> None:
        """Update the bottom-centered caption (used during live PL/EN retranslation)."""
        self._title_lbl.setText(title)


def configure_large_ribbon_button(btn: QToolButton, *, icon_size: int = 24) -> QToolButton:
    """Style a Ribbon button with a large icon stacked above its concise label."""
    btn.setIconSize(QSize(icon_size, icon_size))
    btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    btn.setProperty("ribbonLarge", True)
    btn.setMinimumWidth(52)
    return btn


def configure_compact_ribbon_button(btn: QToolButton, *, icon_size: int = 16) -> QToolButton:
    """Style a compact Ribbon button with icon beside its label."""
    btn.setIconSize(QSize(icon_size, icon_size))
    btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    btn.setProperty("ribbonCompact", True)
    return btn
