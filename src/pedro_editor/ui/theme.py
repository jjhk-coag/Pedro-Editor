"""Modern Fluent-inspired Light & Dark QSS theme engine (100% offline)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QByteArray, QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap, QWheelEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QProxyStyle,
    QScrollArea,
    QSlider,
    QStyle,
    QStyleOption,
    QWidget,
)

from pedro_editor.ui.preferences import ThemeMode

EffectiveTheme = Literal["light", "dark"]
TOOLTIP_WAKEUP_DELAY_MS = 250
PROCESSING_TOOLTIP_DELAY_MS = 500
_THEME_ICON_DIR = Path(tempfile.gettempdir()) / "pedro_editor_theme_icons"


class FocusOnlyWheelFilter(QObject):
    """Require explicit click-focus before wheel changes SpinBox/ComboBox/Slider values."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._forwarding = False

    @staticmethod
    def _value_control(obj: QObject) -> QWidget | None:
        if isinstance(obj, (QAbstractSpinBox, QComboBox, QSlider)):
            return obj
        if isinstance(obj, QLineEdit) and isinstance(obj.parent(), (QAbstractSpinBox, QComboBox)):
            return obj.parent()
        return None

    @staticmethod
    def _enforce_strong_focus(ctrl: QWidget) -> None:
        if ctrl.focusPolicy() == Qt.FocusPolicy.WheelFocus:
            ctrl.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @staticmethod
    def _is_explicitly_focused(ctrl: QWidget) -> bool:
        if ctrl.hasFocus():
            return True
        if isinstance(ctrl, (QAbstractSpinBox, QComboBox)):
            le = ctrl.lineEdit()
            if le is not None and le.hasFocus():
                return True
        return False

    @staticmethod
    def _find_scroll_area(ctrl: QWidget) -> QScrollArea | None:
        cur = ctrl.parentWidget()
        while cur is not None:
            if isinstance(cur, QScrollArea):
                return cur
            cur = cur.parentWidget()
        return None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        ev_type = event.type()
        if ev_type != QEvent.Type.Wheel:
            if ev_type == QEvent.Type.Enter:
                ctrl = self._value_control(obj)
                if ctrl is not None:
                    self._enforce_strong_focus(ctrl)
            return False

        if self._forwarding:
            return False

        ctrl = self._value_control(obj)
        if ctrl is None:
            return False

        self._enforce_strong_focus(ctrl)
        if self._is_explicitly_focused(ctrl):
            return False

        # Forward wheel smoothly to enclosing QScrollArea so docks still scroll cleanly
        scroll_area = self._find_scroll_area(ctrl)
        if scroll_area is not None and isinstance(event, QWheelEvent):
            vsb = scroll_area.verticalScrollBar()
            hsb = scroll_area.horizontalScrollBar()
            dy = event.angleDelta().y()
            dx = event.angleDelta().x()
            self._forwarding = True
            try:
                if dy != 0 and vsb.maximum() > vsb.minimum():
                    step = max(16, vsb.singleStep() * 3)
                    vsb.setValue(vsb.value() - round(dy / 120.0 * step))
                elif dx != 0 and hsb.maximum() > hsb.minimum():
                    step = max(16, hsb.singleStep() * 3)
                    hsb.setValue(hsb.value() - round(dx / 120.0 * step))
            finally:
                self._forwarding = False

        event.ignore()
        return True


def _ensure_chevron_icons(effective: EffectiveTheme) -> dict[str, str]:
    """Render crisp cached 12x12 SVG icons for chevrons, close ×, and checkbox ✓."""
    _THEME_ICON_DIR.mkdir(parents=True, exist_ok=True)
    color = "#E6EAF2" if effective == "dark" else "#1E293B"
    disabled_color = "#5A6374" if effective == "dark" else "#94A3B8"
    close_color = "#E6EAF2" if effective == "dark" else "#1E293B"
    float_fill = "#1E222B" if effective == "dark" else "#FFFFFF"
    specs = {
        "up": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.5 7.5L6 4l3.5 3.5" fill="none" stroke="{color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "down": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="{color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "up_disabled": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.5 7.5L6 4l3.5 3.5" fill="none" stroke="{disabled_color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "down_disabled": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.5 4.5L6 8l3.5-3.5" fill="none" stroke="{disabled_color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "close": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<path d="M2.8 2.8l6.4 6.4M9.2 2.8l-6.4 6.4" fill="none" stroke="{close_color}" '
            f'stroke-width="1.9" stroke-linecap="round"/></svg>'
        ),
        "float": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            f'<rect x="3.5" y="1.8" width="6.7" height="6.2" rx="1" fill="none" '
            f'stroke="{close_color}" stroke-width="1.3"/>'
            f'<rect x="1.8" y="4" width="6.7" height="6.2" rx="1" fill="{float_fill}" '
            f'stroke="{close_color}" stroke-width="1.3"/></svg>'
        ),
        "check": (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
            '<path d="M2.2 6.2L4.8 8.8L9.8 3.2" fill="none" stroke="#FFFFFF" '
            'stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
    }
    urls: dict[str, str] = {}
    for key, svg in specs.items():
        prefix = "chevron" if key in ("up", "down", "up_disabled", "down_disabled") else "ui"
        path = _THEME_ICON_DIR / f"{prefix}_{effective}_{key}.png"
        if not path.is_file():
            pm = QPixmap(12, 12)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(p)
            p.end()
            pm.save(str(path), "PNG")
        urls[key] = path.as_posix()
    return urls


class FastTooltipProxyStyle(QProxyStyle):
    """QProxyStyle for fast tooltips and crisp dock close/float titlebar icons."""

    def standardIcon(  # noqa: N802
        self,
        standard_icon: QStyle.StandardPixmap,
        option: QStyleOption | None = None,
        widget: QWidget | None = None,
    ) -> QIcon:
        if standard_icon in (
            QStyle.StandardPixmap.SP_TitleBarCloseButton,
            QStyle.StandardPixmap.SP_TitleBarNormalButton,
        ):
            app = QApplication.instance()
            dark = False
            if app is not None:
                ss = getattr(app, "styleSheet", lambda: "")()
                dark = "#1E222B" in ss or "#262A33" in ss
            key = (
                "close"
                if standard_icon is QStyle.StandardPixmap.SP_TitleBarCloseButton
                else "float"
            )
            urls = _ensure_chevron_icons("dark" if dark else "light")
            path = Path(urls[key])
            if path.is_file():
                return QIcon(str(path))
        return super().standardIcon(standard_icon, option, widget)

    def styleHint(  # noqa: N802
        self,
        hint: QStyle.StyleHint,
        option: QStyleOption | None = None,
        widget: QWidget | None = None,
        return_data: object = None,
    ) -> int:
        if hint is QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            cur = widget
            for _ in range(3):
                if cur is None:
                    break
                custom = cur.property("tooltipDelayMs")
                if isinstance(custom, int) and not isinstance(custom, bool) and custom >= 0:
                    return custom
                cur = cur.parentWidget()
            return TOOLTIP_WAKEUP_DELAY_MS
        if hint is QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            return 150
        return super().styleHint(hint, option, widget, return_data)

_LIGHT_PALETTE = {
    "bg": "#F4F6F9",
    "surface": "#FFFFFF",
    "surface_alt": "#EEF2F6",
    "border": "#CBD5E1",
    "border_strong": "#94A3B8",
    "text": "#0F172A",
    "text_muted": "#475569",
    "disabled_text": "#94A3B8",
    "disabled_bg": "#E9EEF4",
    "disabled_border": "#DCE3EC",
    "accent": "#2563EB",
    "accent_hover": "#1D4ED8",
    "accent_pressed": "#1E40AF",
    "accent_soft": "#DBEAFE",
    "selection_bg": "#BFDBFE",
    "dock_title": "#E2E8F0",
    "scrollbar_handle": "#94A3B8",
    "scrollbar_hover": "#64748B",
}

_DARK_PALETTE = {
    "bg": "#181B21",
    "surface": "#22262E",
    "surface_alt": "#2A2F3A",
    "border": "#363D4A",
    "border_strong": "#4C5566",
    "text": "#E6EAF2",
    "text_muted": "#9AA5B8",
    "disabled_text": "#5A6374",
    "disabled_bg": "#1D2028",
    "disabled_border": "#2A303C",
    "accent": "#3B82F6",
    "accent_hover": "#2563EB",
    "accent_pressed": "#1D4ED8",
    "accent_soft": "#1E3A5F",
    "selection_bg": "#2B4C7E",
    "dock_title": "#262B35",
    "scrollbar_handle": "#4C5566",
    "scrollbar_hover": "#667288",
}


def resolve_effective_theme(
    mode: ThemeMode,
    app: QApplication | None = None,
) -> EffectiveTheme:
    """Resolve ``ThemeMode`` into concrete ``'light'`` or ``'dark'``."""
    _ = app
    if mode is ThemeMode.LIGHT:
        return "light"
    if mode is ThemeMode.DARK:
        return "dark"
    try:
        hints = QGuiApplication.styleHints()
        if hints is not None and hints.colorScheme() == Qt.ColorScheme.Dark:
            return "dark"
    except Exception:
        pass
    return "light"


def build_stylesheet(effective: EffectiveTheme) -> str:
    """Generate a cohesive Windows 11 Fluent-inspired QSS stylesheet."""
    p = _DARK_PALETTE if effective == "dark" else _LIGHT_PALETTE
    chev = _ensure_chevron_icons(effective)
    return f"""
QWidget {{
    background-color: {p["bg"]};
    color: {p["text"]};
    font-family: "Segoe UI", "Arial", sans-serif;
    font-size: 9pt;
}}

QMainWindow, QDialog {{
    background-color: {p["bg"]};
}}

QLabel {{
    background-color: transparent;
}}

QLabel[muted="true"] {{
    color: {p["text_muted"]};
}}

QLabel:disabled {{
    color: {p["disabled_text"]};
}}

QToolTip {{
    background-color: {p["surface"]};
    color: {p["text"]};
    border: 1px solid {p["border_strong"]};
    border-radius: 6px;
    padding: 5px 8px;
}}

QFrame[separator="true"] {{
    color: {p["border"]};
    background-color: {p["border"]};
    max-width: 1px;
    margin: 2px 2px;
}}

QTabWidget::pane {{
    border: 1px solid {p["border"]};
    border-radius: 6px;
    background-color: {p["surface"]};
    top: -1px;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {p["text_muted"]};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 5px 10px;
    margin-right: 2px;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: {p["text"]};
    background-color: {p["surface_alt"]};
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
}}

QTabBar::tab:selected {{
    color: {p["accent"]};
    border-bottom: 2px solid {p["accent"]};
    background-color: {p["surface"]};
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    font-weight: 600;
}}

QTabBar::close-button {{
    image: url("{chev["close"]}");
    subcontrol-position: right;
    width: 12px;
    height: 12px;
    padding: 2px;
    margin-left: 4px;
    border-radius: 3px;
}}

QTabBar::close-button:hover {{
    background-color: {p["border_strong"]};
}}

QGroupBox {{
    border: 1px solid {p["border"]};
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 8px;
    background-color: {p["surface"]};
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 4px;
    color: {p["text_muted"]};
    background-color: {p["surface"]};
}}

QPushButton, QToolButton {{
    background-color: {p["surface_alt"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 5px;
    padding: 4px 8px;
}}

QPushButton:hover, QToolButton:hover {{
    border-color: {p["border_strong"]};
    background-color: {p["selection_bg"]};
}}

QPushButton:pressed, QToolButton:pressed {{
    background-color: {p["accent_soft"]};
}}

QPushButton:disabled, QToolButton:disabled {{
    color: {p["disabled_text"]};
    background-color: {p["disabled_bg"]};
    border-color: {p["disabled_border"]};
}}

QPushButton:disabled:hover, QToolButton:disabled:hover {{
    background-color: {p["disabled_bg"]};
    border-color: {p["disabled_border"]};
}}

QToolButton:checked {{
    background-color: {p["accent_soft"]};
    border-color: {p["accent"]};
    color: {p["accent"]};
    font-weight: 600;
}}

QToolButton[compactIcon="true"], QPushButton[compactIcon="true"] {{
    background-color: {p["surface_alt"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 4px;
    padding: 2px;
}}

QToolButton[compactIcon="true"]:hover, QPushButton[compactIcon="true"]:hover {{
    border-color: {p["border_strong"]};
    background-color: {p["selection_bg"]};
}}

QToolButton[compactIcon="true"]:pressed, QPushButton[compactIcon="true"]:pressed {{
    background-color: {p["accent_soft"]};
    border-color: {p["accent"]};
}}

QToolButton[compactIcon="true"]:checked, QPushButton[compactIcon="true"]:checked {{
    background-color: {p["accent_soft"]};
    border-color: {p["accent"]};
    color: {p["accent"]};
    font-weight: 600;
}}

QToolButton[compactIcon="true"]:checked:hover, QPushButton[compactIcon="true"]:checked:hover {{
    background-color: {p["selection_bg"]};
    border-color: {p["accent"]};
}}

QToolButton[compactIcon="true"]:disabled,
QToolButton[compactIcon="true"]:disabled:hover,
QPushButton[compactIcon="true"]:disabled,
QPushButton[compactIcon="true"]:disabled:hover {{
    color: {p["disabled_text"]};
    background-color: {p["disabled_bg"]};
    border-color: {p["disabled_border"]};
}}

QToolButton[popupMode="1"] {{
    padding-right: 16px;
}}

QToolButton::menu-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 14px;
    background-color: transparent;
    border: none;
    border-left: 1px solid transparent;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
}}

QToolButton::menu-button:hover {{
    background-color: {p["selection_bg"]};
    border-left: 1px solid {p["border"]};
}}

QToolButton::menu-button:pressed, QToolButton::menu-button:open {{
    background-color: {p["accent_soft"]};
    border-left: 1px solid {p["accent"]};
}}

QToolButton::menu-button:disabled {{
    background-color: transparent;
    border-left: 1px solid transparent;
}}

QToolButton::menu-arrow {{
    image: url("{chev["down"]}");
    width: 9px;
    height: 9px;
}}

QToolButton::menu-arrow:disabled {{
    image: url("{chev["down_disabled"]}");
    width: 9px;
    height: 9px;
}}

QToolButton::menu-indicator {{
    image: url("{chev["down"]}");
    subcontrol-origin: padding;
    subcontrol-position: bottom right;
    width: 8px;
    height: 8px;
    right: 2px;
    bottom: 2px;
}}

QToolButton::menu-indicator:disabled {{
    image: url("{chev["down_disabled"]}");
}}

QCheckBox {{
    spacing: 6px;
    color: {p["text"]};
}}

QCheckBox:disabled {{
    color: {p["disabled_text"]};
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border: 1.5px solid {p["border_strong"]};
    border-radius: 3px;
    background-color: {p["surface"]};
}}

QCheckBox::indicator:hover {{
    border-color: {p["accent"]};
}}

QCheckBox::indicator:checked {{
    background-color: {p["accent"]};
    border-color: {p["accent"]};
    image: url("{chev["check"]}");
}}

QCheckBox::indicator:disabled {{
    border-color: {p["disabled_border"]};
    background-color: {p["disabled_bg"]};
}}

QPushButton[primary="true"] {{
    background-color: {p["accent"]};
    color: #FFFFFF;
    border: 1px solid {p["accent"]};
    font-weight: 600;
    padding: 6px 14px;
}}

QPushButton[primary="true"]:hover {{
    background-color: {p["accent_hover"]};
    border-color: {p["accent_hover"]};
}}

QPushButton[primary="true"]:pressed {{
    background-color: {p["accent_pressed"]};
    border-color: {p["accent_pressed"]};
}}

QPushButton[primary="true"]:disabled {{
    background-color: {p["disabled_bg"]};
    border-color: {p["disabled_border"]};
    color: {p["disabled_text"]};
}}

QLineEdit, QPlainTextEdit, QTextEdit, QListWidget, QTableWidget {{
    background-color: {p["surface"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 5px;
    padding: 3px 6px;
    selection-background-color: {p["accent"]};
    selection-color: #FFFFFF;
}}

QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    color: {p["disabled_text"]};
    background-color: {p["disabled_bg"]};
    border-color: {p["disabled_border"]};
}}

QSpinBox, QDoubleSpinBox {{
    background-color: {p["surface"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 5px;
    padding: 2px 20px 2px 6px;
    selection-background-color: {p["accent"]};
    selection-color: #FFFFFF;
}}

QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 17px;
    border-left: 1px solid {p["border"]};
    border-top-right-radius: 4px;
    background-color: {p["surface_alt"]};
}}

QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 17px;
    border-left: 1px solid {p["border"]};
    border-top: 1px solid {p["border"]};
    border-bottom-right-radius: 4px;
    background-color: {p["surface_alt"]};
}}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {p["selection_bg"]};
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{chev["up"]}");
    width: 9px;
    height: 9px;
}}

QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{
    image: url("{chev["up_disabled"]}");
    width: 9px;
    height: 9px;
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{chev["down"]}");
    width: 9px;
    height: 9px;
}}

QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{
    image: url("{chev["down_disabled"]}");
    width: 9px;
    height: 9px;
}}

QSpinBox::up-button:disabled, QDoubleSpinBox::up-button:disabled,
QSpinBox::down-button:disabled, QDoubleSpinBox::down-button:disabled {{
    background-color: {p["disabled_bg"]};
    border-color: {p["disabled_border"]};
}}

QComboBox {{
    background-color: {p["surface"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 5px;
    padding: 3px 22px 3px 6px;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {p["accent"]};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 18px;
    border-left: 1px solid {p["border"]};
    border-top-right-radius: 4px;
    border-bottom-right-radius: 4px;
    background-color: {p["surface_alt"]};
}}

QComboBox::drop-down:disabled {{
    background-color: {p["disabled_bg"]};
    border-left: 1px solid {p["disabled_border"]};
}}

QComboBox::down-arrow {{
    image: url("{chev["down"]}");
    width: 9px;
    height: 9px;
}}

QComboBox::down-arrow:disabled {{
    image: url("{chev["down_disabled"]}");
    width: 9px;
    height: 9px;
}}

QListWidget::item:selected, QTableWidget::item:selected {{
    background-color: {p["selection_bg"]};
    color: {p["text"]};
}}

QDockWidget {{
    titlebar-close-icon: url("{chev["close"]}");
    titlebar-normal-icon: url("{chev["float"]}");
}}

QDockWidget::close-button, QDockWidget::float-button {{
    subcontrol-origin: margin;
    subcontrol-position: center right;
    border: 1px solid {p["border"]};
    border-radius: 4px;
    background-color: {p["surface_alt"]};
    width: 18px;
    height: 18px;
    padding: 0px;
    icon-size: 12px;
}}

QDockWidget::close-button {{
    right: 4px;
}}

QDockWidget::float-button {{
    right: 25px;
}}

QDockWidget::close-button:hover, QDockWidget::float-button:hover {{
    background-color: {p["selection_bg"]};
    border-color: {p["border_strong"]};
}}

QDockWidget::title {{
    background-color: {p["dock_title"]};
    color: {p["text"]};
    padding: 6px 50px 6px 8px;
    min-height: 22px;
    border: 1px solid {p["border"]};
    border-radius: 4px;
    font-weight: 600;
}}

QWidget#dockTitleBar {{
    background-color: {p["dock_title"]};
    border-bottom: 1px solid {p["border"]};
}}

QLabel#dockTitleLabel {{
    color: {p["text"]};
    font-weight: 600;
    font-size: 9.5pt;
    background-color: transparent;
}}

QToolButton[dockTitleBtn="true"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 0px;
}}

QToolButton[dockTitleBtn="true"]:hover {{
    background-color: {p["selection_bg"]};
    border-color: {p["border_strong"]};
}}

QToolButton[dockTitleBtn="true"]:pressed {{
    background-color: {p["accent_soft"]};
    border-color: {p["accent"]};
}}

QToolButton[dockTitleBtn="true"]:disabled,
QToolButton[dockTitleBtn="true"]:disabled:hover {{
    color: {p["disabled_text"]};
    background-color: transparent;
    border-color: transparent;
}}

QToolButton[dockCloseBtn="true"]:hover {{
    background-color: #C42B1C;
    border-color: #C42B1C;
}}

QMenu {{
    background-color: {p["surface"]};
    color: {p["text"]};
    border: 1px solid {p["border_strong"]};
    border-radius: 6px;
    padding: 4px;
}}

QMenu::item {{
    padding: 5px 18px 5px 10px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: {p["accent_soft"]};
    color: {p["text"]};
}}

QMenu::item:disabled {{
    color: {p["disabled_text"]};
    background-color: transparent;
}}

QMenu::item:disabled:selected {{
    color: {p["disabled_text"]};
    background-color: transparent;
}}

QMenu::separator {{
    height: 1px;
    background-color: {p["border"]};
    margin: 4px 6px;
}}

QProgressBar {{
    background-color: {p["surface_alt"]};
    border: 1px solid {p["border"]};
    border-radius: 4px;
}}

QProgressBar::chunk {{
    background-color: {p["accent"]};
    border-radius: 3px;
}}

QScrollArea {{
    background-color: transparent;
    border: none;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {p["scrollbar_handle"]};
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background: {p["scrollbar_hover"]};
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}

QScrollBar::handle:horizontal {{
    background: {p["scrollbar_handle"]};
    border-radius: 4px;
    min-width: 24px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {p["scrollbar_hover"]};
}}

QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0px;
    height: 0px;
}}

QHeaderView::section {{
    background-color: {p["surface_alt"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    padding: 4px 6px;
    font-weight: 600;
}}

QPushButton#fileTabButton {{
    background-color: #A63A3A;
    color: #FFFFFF;
    border: none;
    border-radius: 4px;
    padding: 5px 14px;
    font-weight: 700;
}}

QPushButton#fileTabButton:hover {{
    background-color: #8F2D2D;
}}

QPushButton#fileTabButton:pressed, QPushButton#fileTabButton:checked {{
    background-color: #7A2424;
}}

QWidget#backstageRail {{
    background-color: #9E3535;
}}

QPushButton[backstageNav="true"] {{
    background-color: transparent;
    color: #FFFFFF;
    border: none;
    border-radius: 4px;
    padding: 8px 14px;
    text-align: left;
    font-weight: 500;
}}

QPushButton[backstageNav="true"]:hover {{
    background-color: rgba(255, 255, 255, 0.14);
}}

QPushButton[backstageNav="true"]:checked {{
    background-color: #7A2424;
    font-weight: 700;
}}

QPushButton[backstageNav="true"]:disabled {{
    color: rgba(255, 255, 255, 0.36);
    background-color: transparent;
}}

QPushButton[backstageNav="true"]:disabled:hover {{
    color: rgba(255, 255, 255, 0.36);
    background-color: transparent;
}}

QLabel[ribbonGroupTitle="true"] {{
    color: {p["text_muted"]};
    font-size: 7.5pt;
    padding-top: 1px;
}}

QToolButton[ribbonLarge="true"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 3px 4px;
    font-size: 8pt;
}}

QToolButton[ribbonLarge="true"][popupMode="1"] {{
    padding: 3px 16px 3px 5px;
}}

QToolButton[ribbonLarge="true"]:hover {{
    background-color: {p["selection_bg"]};
    border-color: {p["border"]};
}}

QToolButton[ribbonLarge="true"]:checked {{
    background-color: {p["accent_soft"]};
    border-color: {p["accent"]};
    color: {p["accent"]};
    font-weight: 600;
}}

QToolButton[ribbonLarge="true"]:disabled,
QToolButton[ribbonLarge="true"]:disabled:hover {{
    color: {p["disabled_text"]};
    background-color: transparent;
    border-color: transparent;
}}

QToolButton[ribbonCompact="true"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 2px 3px;
    font-size: 8pt;
}}

QToolButton[ribbonCompact="true"]:hover {{
    background-color: {p["selection_bg"]};
    border-color: {p["border"]};
}}

QToolButton[ribbonCompact="true"]:checked {{
    background-color: {p["accent_soft"]};
    border-color: {p["accent"]};
    color: {p["accent"]};
    font-weight: 600;
}}

QToolButton[ribbonCompact="true"]:disabled,
QToolButton[ribbonCompact="true"]:disabled:hover {{
    color: {p["disabled_text"]};
    background-color: transparent;
    border-color: transparent;
}}

QWidget#docStatusBar {{
    background-color: {p["surface_alt"]};
    border-top: 1px solid {p["border"]};
}}

QWidget#processingHeaderBar {{
    background-color: {p["surface"]};
    border-bottom: 1px solid {p["border"]};
}}

QWidget#qatBar {{
    background-color: transparent;
}}

QToolButton[qatButton="true"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 3px 5px;
}}

QToolButton[qatButton="true"]:hover {{
    background-color: {p["surface_alt"]};
    border-color: {p["border"]};
}}

QToolButton[qatButton="true"]:pressed {{
    background-color: {p["accent_soft"]};
}}

QToolButton[qatButton="true"]:disabled,
QToolButton[qatButton="true"]:disabled:hover {{
    color: {p["disabled_text"]};
    background-color: transparent;
    border-color: transparent;
}}
"""


def apply_theme(app: QApplication, mode: ThemeMode) -> EffectiveTheme:
    """Resolve and apply the selected theme stylesheet, tooltip proxy, and wheel guard."""
    if not getattr(app, "_pedro_proxy_style_installed", False):
        if not isinstance(app.style(), FastTooltipProxyStyle):
            app.setStyle(FastTooltipProxyStyle(app.style()))
        app._pedro_proxy_style_installed = True  # type: ignore[attr-defined]
    if not getattr(app, "_pedro_wheel_filter_installed", False):
        wheel_filter = FocusOnlyWheelFilter(app)
        app.installEventFilter(wheel_filter)
        app._pedro_wheel_filter = wheel_filter  # type: ignore[attr-defined]
        app._pedro_wheel_filter_installed = True  # type: ignore[attr-defined]
    effective = resolve_effective_theme(mode, app)
    qss = build_stylesheet(effective)
    if app.styleSheet() != qss:
        if app.styleSheet():
            app.setStyleSheet("")
        app.setStyleSheet(qss)
    return effective
