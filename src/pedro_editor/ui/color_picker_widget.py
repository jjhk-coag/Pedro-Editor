"""Dual-color quick-swap control and recent-colors popup menu."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from pedro_editor.ui.extended_tooltips import set_extended_tooltip
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.preferences import AppPreferences

DEFAULT_RECENT_COLORS: tuple[str, ...] = (
    "#DC2626",
    "#2563EB",
    "#059669",
    "#0F172A",
)

QUICK_SWATCHES: tuple[str, ...] = (
    "#0F172A",
    "#FFFFFF",
    "#DC2626",
    "#2563EB",
    "#059669",
    "#D97706",
    "#EAB308",
    "#7C3AED",
    "#0891B2",
    "#64748B",
)


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return QColor.fromRgbF(rgb[0], rgb[1], rgb[2]).name().upper()


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    c = QColor(hex_color)
    if not c.isValid():
        return (0.0, 0.0, 0.0)
    return (c.redF(), c.greenF(), c.blueF())


def show_color_menu_with_recents(
    anchor: QWidget,
    current_rgb: tuple[float, float, float],
    prefs: AppPreferences | None,
    lang: str,
    on_picked: Callable[[tuple[float, float, float]], None],
) -> None:
    """Open a compact color popup with Recent Colors, Quick Swatches, and full picker."""
    menu = QMenu(anchor)
    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(8, 6, 8, 6)
    layout.setSpacing(6)

    def _pick(hex_col: str) -> None:
        menu.close()
        rgb = _hex_to_rgb(hex_col)
        if prefs is not None:
            prefs.add_recent_color(hex_col)
        on_picked(rgb)

    recents = prefs.get_recent_colors() if prefs is not None else []
    if recents:
        r_lbl = QLabel(tr("colors_recent", lang))
        r_lbl.setProperty("muted", True)
        layout.addWidget(r_lbl)
        r_row = QHBoxLayout()
        r_row.setSpacing(3)
        for hx in recents[:10]:
            b = QToolButton()
            b.setFixedSize(20, 20)
            b.setToolTip(hx)
            b.setStyleSheet(
                f"background-color: {hx}; border: 1px solid #64748B; border-radius: 3px;"
            )
            b.clicked.connect(lambda _c=False, h=hx: _pick(h))
            r_row.addWidget(b)
        r_row.addStretch(1)
        layout.addLayout(r_row)

    q_lbl = QLabel(tr("colors_quick", lang))
    q_lbl.setProperty("muted", True)
    layout.addWidget(q_lbl)
    grid = QGridLayout()
    grid.setSpacing(3)
    for idx, hx in enumerate(QUICK_SWATCHES):
        b = QToolButton()
        b.setFixedSize(22, 22)
        b.setToolTip(hx)
        b.setStyleSheet(
            f"background-color: {hx}; border: 1px solid #64748B; border-radius: 3px;"
        )
        b.clicked.connect(lambda _c=False, h=hx: _pick(h))
        grid.addWidget(b, idx // 5, idx % 5)
    layout.addLayout(grid)

    w_act = QWidgetAction(menu)
    w_act.setDefaultWidget(container)
    menu.addAction(w_act)
    menu.addSeparator()

    more_act = menu.addAction(tr("colors_more", lang))

    def _open_dialog() -> None:
        initial = QColor.fromRgbF(current_rgb[0], current_rgb[1], current_rgb[2])
        chosen = QColorDialog.getColor(initial, anchor, tr("viewer_choose_color", lang))
        if chosen.isValid():
            hx = chosen.name().upper()
            if prefs is not None:
                prefs.add_recent_color(hx)
            on_picked((chosen.redF(), chosen.greenF(), chosen.blueF()))

    more_act.triggered.connect(_open_dialog)
    menu.exec(anchor.mapToGlobal(QPoint(0, anchor.height())))


class DualColorControl(QWidget):
    """Two-slot color switcher: click inactive slot to swap instantly, or active to pick."""

    active_color_changed = Signal(object)
    recent_colors_changed = Signal()

    def __init__(
        self,
        *,
        color1: tuple[float, float, float] = (0.08, 0.22, 0.72),
        color2: tuple[float, float, float] = (0.85, 0.12, 0.12),
        preferences: AppPreferences | None = None,
        lang: str = DEFAULT_LANGUAGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._colors: list[tuple[float, float, float]] = [color1, color2]
        self._active_slot: int = 0
        self._prefs = preferences
        self._lang = lang

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        self._slot_btns: list[QToolButton] = []
        for idx in (0, 1):
            btn = QToolButton()
            btn.setFixedSize(22, 22)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._on_slot_clicked(i))
            layout.addWidget(btn)
            self._slot_btns.append(btn)

        self._menu_btn = QToolButton()
        self._menu_btn.setText("▾")
        self._menu_btn.setFixedSize(20, 22)
        self._menu_btn.setStyleSheet("padding: 0px; font-size: 11px;")
        self._menu_btn.setIconSize(QSize(10, 10))
        self._menu_btn.clicked.connect(self._open_active_menu)
        layout.addWidget(self._menu_btn)

        self.retranslate_ui(lang)
        self._refresh_swatches()

    @property
    def active_slot(self) -> int:
        return self._active_slot

    @property
    def active_color(self) -> tuple[float, float, float]:
        return self._colors[self._active_slot]

    def set_lang(self, lang: str) -> None:
        self.retranslate_ui(lang)

    def retranslate_ui(self, lang: str) -> None:
        self._lang = lang
        self._slot_btns[0].setToolTip(tr("dual_color_slot1", lang))
        self._slot_btns[1].setToolTip(tr("dual_color_slot2", lang))
        self._menu_btn.setToolTip(tr("colors_recent", lang))
        desc = tr("ext_tip_dual_color", lang)
        set_extended_tooltip(self._slot_btns[0], desc)
        set_extended_tooltip(self._slot_btns[1], desc)
        set_extended_tooltip(self._menu_btn, desc)

    def set_active_color(self, rgb: tuple[float, float, float]) -> None:
        self._colors[self._active_slot] = (float(rgb[0]), float(rgb[1]), float(rgb[2]))
        self._refresh_swatches()

    def switch_slot(self, slot: int) -> None:
        idx = 1 if slot == 1 else 0
        if idx != self._active_slot:
            self._active_slot = idx
            self._refresh_swatches()
            self.active_color_changed.emit(self.active_color)

    def _on_slot_clicked(self, idx: int) -> None:
        if idx != self._active_slot:
            self.switch_slot(idx)
            return
        self._open_active_menu()

    def _open_active_menu(self) -> None:
        def _picked(rgb: tuple[float, float, float]) -> None:
            self._colors[self._active_slot] = rgb
            self._refresh_swatches()
            self.recent_colors_changed.emit()
            self.active_color_changed.emit(rgb)

        show_color_menu_with_recents(
            self._slot_btns[self._active_slot],
            self.active_color,
            self._prefs,
            self._lang,
            _picked,
        )

    def _refresh_swatches(self) -> None:
        for idx, btn in enumerate(self._slot_btns):
            hx = _rgb_to_hex(self._colors[idx])
            if idx == self._active_slot:
                btn.setStyleSheet(
                    f"background-color: {hx}; border: 2px solid #2563EB; border-radius: 4px;"
                )
            else:
                btn.setStyleSheet(
                    f"background-color: {hx}; border: 1px solid #94A3B8; border-radius: 4px;"
                )


class RecentColorsStrip(QWidget):
    """Compact ribbon palette showing a subtle title above 4 live-synced recent color swatches."""

    color_selected = Signal(object)

    def __init__(
        self,
        *,
        preferences: AppPreferences | None = None,
        lang: str = DEFAULT_LANGUAGE,
        swatch_count: int = 4,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._prefs = preferences
        self._lang = lang
        self._swatch_count = max(1, int(swatch_count))
        self._hex_colors: list[str] = list(DEFAULT_RECENT_COLORS[: self._swatch_count])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(2)

        self._title_lbl = QLabel()
        self._title_lbl.setProperty("muted", True)
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._title_lbl.setStyleSheet("font-size: 7.5pt; padding: 0px;")
        layout.addWidget(self._title_lbl)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        self._swatch_btns: list[QToolButton] = []
        for idx in range(self._swatch_count):
            btn = QToolButton()
            btn.setFixedSize(18, 18)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._on_swatch_clicked(i))
            row.addWidget(btn)
            self._swatch_btns.append(btn)
        row.addStretch(1)
        layout.addLayout(row)

        self.retranslate_ui(lang)
        self.refresh()

    @property
    def swatch_buttons(self) -> tuple[QToolButton, ...]:
        """Tuple of the 4 swatch ``QToolButton`` widgets."""
        return tuple(self._swatch_btns)

    @property
    def title_label(self) -> QLabel:
        """Subtle caption label rendered above the swatches."""
        return self._title_lbl

    @property
    def swatch_colors(self) -> tuple[str, ...]:
        """Current uppercase ``#RRGGBB`` strings shown in the strip."""
        return tuple(self._hex_colors)

    def _compute_palette(self) -> list[str]:
        merged: list[str] = []
        if self._prefs is not None:
            for hx in self._prefs.get_recent_colors():
                norm = hx.strip().upper()
                if norm.startswith("#") and norm not in merged:
                    merged.append(norm)
        for hx in DEFAULT_RECENT_COLORS:
            if hx not in merged:
                merged.append(hx)
        return merged[: self._swatch_count]

    def refresh(self) -> None:
        """Reload swatches from ``AppPreferences`` (padded with classic defaults)."""
        self._hex_colors = self._compute_palette()
        tip_desc = tr("ext_tip_recent_colors", self._lang)
        title_txt = tr("colors_recent_short", self._lang)
        for btn, hx in zip(self._swatch_btns, self._hex_colors, strict=True):
            btn.setStyleSheet(
                f"background-color: {hx}; border: 1px solid #64748B; "
                f"border-radius: 3px; padding: 0px;"
            )
            btn.setToolTip(f"{title_txt}: {hx}")
            set_extended_tooltip(btn, tip_desc)

    def record_color(self, rgb_or_hex: tuple[float, float, float] | str) -> None:
        """Record a color into ``AppPreferences`` and refresh the 4 visible swatches."""
        hx = (
            rgb_or_hex.strip().upper()
            if isinstance(rgb_or_hex, str)
            else _rgb_to_hex(rgb_or_hex)
        )
        if self._prefs is not None:
            self._prefs.add_recent_color(hx)
            self.refresh()
            return
        updated = [hx] + [c for c in self._hex_colors if c != hx]
        self._hex_colors = updated[: self._swatch_count]
        tip_desc = tr("ext_tip_recent_colors", self._lang)
        title_txt = tr("colors_recent_short", self._lang)
        for btn, col in zip(self._swatch_btns, self._hex_colors, strict=True):
            btn.setStyleSheet(
                f"background-color: {col}; border: 1px solid #64748B; "
                f"border-radius: 3px; padding: 0px;"
            )
            btn.setToolTip(f"{title_txt}: {col}")
            set_extended_tooltip(btn, tip_desc)

    def retranslate_ui(self, lang: str) -> None:
        self._lang = lang
        self._title_lbl.setText(tr("colors_recent_short", lang))
        self.refresh()

    def _on_swatch_clicked(self, idx: int) -> None:
        if 0 <= idx < len(self._hex_colors):
            hx = self._hex_colors[idx]
            rgb = _hex_to_rgb(hx)
            self.record_color(hx)
            self.color_selected.emit(rgb)
