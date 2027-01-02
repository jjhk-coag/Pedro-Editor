"""Two-stage tooltip engine: quick 0.25 s short tip upgrading at 2.0 s to a rich HTML card."""

from __future__ import annotations

import html
import re
import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer
from PySide6.QtGui import QCursor, QHelpEvent
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

EXTENDED_TOOLTIP_DELAY_MS = 2000
_MOVE_TOLERANCE_PX = 6
_SHORTCUT_RE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")
_CANCEL_EVENTS = frozenset(
    {
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.KeyPress,
        QEvent.Type.Wheel,
        QEvent.Type.WindowDeactivate,
        QEvent.Type.ApplicationDeactivate,
    }
)
_WATCHED_EVENTS = _CANCEL_EVENTS | frozenset(
    {
        QEvent.Type.Leave,
        QEvent.Type.Hide,
        QEvent.Type.Enter,
        QEvent.Type.MouseMove,
        QEvent.Type.ToolTip,
    }
)


def set_extended_tooltip(widget: QWidget, description: str) -> None:
    """Attach a localized extended description shown when hovering for 2.0 seconds."""
    widget.setProperty("extendedTooltip", description)


def _is_dark_theme_active() -> bool:
    app = QApplication.instance()
    if app is None:
        return False
    ss = getattr(app, "styleSheet", lambda: "")()
    return "#181B21" in ss or "#22262E" in ss


def _extract_title_and_reason(
    short_tip: str, fallback_title: str
) -> tuple[str, str | None, str | None]:
    """Split short tooltip into ``(title, shortcut_or_none, disabled_reason_or_none)``."""
    lines = [ln.strip() for ln in short_tip.splitlines() if ln.strip()]
    head = lines[0] if lines else fallback_title.strip()
    disabled_note = " ".join(lines[1:]) if len(lines) > 1 else None

    # Processing buttons put "Label — Long tip" in short_tip; keep only the title part.
    if " — " in head:
        head = head.split(" — ", 1)[0].strip()

    shortcut: str | None = None
    m = _SHORTCUT_RE.match(head)
    if m is not None:
        candidate_sc = m.group(2).strip()
        if any(
            tok in candidate_sc
            for tok in ("Ctrl", "Shift", "Alt", "F1", "F11", "Esc", "Del", "+")
        ):
            head = m.group(1).strip()
            shortcut = candidate_sc

    return (head or fallback_title.strip(), shortcut, disabled_note)


def format_extended_tooltip_html(
    title: str,
    description: str,
    *,
    shortcut: str | None = None,
    disabled_reason: str | None = None,
    dark: bool | None = None,
) -> str:
    """Build a crisp rich-HTML tooltip card compatible with Qt's QTextDocument engine."""
    use_dark = _is_dark_theme_active() if dark is None else dark
    title_col = "#F1F5F9" if use_dark else "#0F172A"
    shortcut_col = "#93C5FD" if use_dark else "#1D4ED8"
    divider_col = "#3E4656" if use_dark else "#CBD5E1"
    desc_col = "#CBD5E1" if use_dark else "#334155"
    reason_col = "#F59E0B" if use_dark else "#B45309"

    esc_title = html.escape(title)
    esc_desc = html.escape(description).replace("\n", "<br/>")
    shortcut_html = (
        f' <span style="font-weight:500; color:{shortcut_col};">'
        f"({html.escape(shortcut)})</span>"
        if shortcut
        else ""
    )
    reason_html = (
        f'<div style="font-size:8pt; color:{reason_col}; margin-top:5px; font-style:italic;">'
        f"{html.escape(disabled_reason)}</div>"
        if disabled_reason
        else ""
    )
    return (
        '<table width="260" cellspacing="0" cellpadding="0"><tr><td>'
        f'<div style="font-weight:600; font-size:9.5pt; color:{title_col};">'
        f"{esc_title}{shortcut_html}</div>"
        f'<hr style="color:{divider_col}; margin-top:4px; margin-bottom:4px;"/>'
        f'<div style="font-size:8.5pt; color:{desc_col};">{esc_desc}</div>'
        f"{reason_html}"
        "</td></tr></table>"
    )


class ExtendedTooltipFilter(QObject):
    """Global event filter upgrading hovered widget tooltips to rich HTML after 2.0 s."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        delay_ms: int = EXTENDED_TOOLTIP_DELAY_MS,
    ) -> None:
        super().__init__(parent)
        self._delay_ms = max(0, int(delay_ms))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._target_ref: weakref.ref[QWidget] | None = None
        self._anchor_global: QPoint | None = None
        self._upgraded_for_current: bool = False

    @property
    def delay_ms(self) -> int:
        """Configured hover duration in milliseconds before showing the extended card."""
        return self._delay_ms

    @staticmethod
    def _resolve_extended_widget(obj: QObject) -> tuple[QWidget, str] | None:
        if not isinstance(obj, QWidget):
            return None
        cur: QWidget | None = obj
        for _ in range(3):
            if cur is None:
                break
            raw = cur.property("extendedTooltip")
            if isinstance(raw, str) and raw.strip():
                return (cur, raw.strip())
            cur = cur.parentWidget()
        return None

    def _current_target(self) -> QWidget | None:
        if self._target_ref is None:
            return None
        try:
            w = self._target_ref()
        except ReferenceError:
            return None
        return w

    def cancel(self) -> None:
        """Cancel any pending extended-tooltip upgrade timer."""
        self._timer.stop()
        self._target_ref = None
        self._anchor_global = None
        self._upgraded_for_current = False

    def _arm(self, widget: QWidget, global_pos: QPoint) -> None:
        self._target_ref = weakref.ref(widget)
        self._anchor_global = QPoint(global_pos)
        self._upgraded_for_current = False
        self._timer.start(self._delay_ms)

    def show_extended_tooltip_for(
        self,
        widget: QWidget,
        global_pos: QPoint | None = None,
    ) -> str | None:
        """Render and display the rich-HTML extended tooltip card for ``widget`` immediately."""
        resolved = self._resolve_extended_widget(widget)
        if resolved is None:
            return None
        target, desc = resolved
        short_tip = target.toolTip() or ""
        fallback = getattr(target, "text", lambda: "")() or target.objectName() or ""
        title, shortcut, disabled_reason = _extract_title_and_reason(short_tip, str(fallback))
        if not title:
            title = desc[:40]
        card_html = format_extended_tooltip_html(
            title,
            desc,
            shortcut=shortcut,
            disabled_reason=disabled_reason,
        )
        pos = (
            global_pos
            if global_pos is not None
            else target.mapToGlobal(QPoint(target.width() // 2, target.height()))
        )
        QToolTip.showText(pos, card_html, target, target.rect())
        self._upgraded_for_current = True
        return card_html

    def _on_timeout(self) -> None:
        target = self._current_target()
        if target is None:
            self.cancel()
            return
        try:
            visible = target.isVisible()
        except RuntimeError:
            self.cancel()
            return
        if not visible:
            self.cancel()
            return

        app = QApplication.instance()
        is_offscreen = (
            isinstance(app, QApplication) and app.platformName().lower() == "offscreen"
        )
        pos = self._anchor_global
        if not is_offscreen:
            cur_pos = QCursor.pos()
            local = target.mapFromGlobal(cur_pos)
            if not target.rect().contains(local):
                self.cancel()
                return
            pos = cur_pos
        elif pos is None:
            pos = target.mapToGlobal(QPoint(target.width() // 2, target.height()))

        self.show_extended_tooltip_for(target, pos)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        ev_type = event.type()
        if ev_type not in _WATCHED_EVENTS:
            return False

        if ev_type in _CANCEL_EVENTS:
            if self._timer.isActive() or self._upgraded_for_current:
                self.cancel()
                QToolTip.hideText()
            return False

        if ev_type in (QEvent.Type.Leave, QEvent.Type.Hide):
            cur = self._current_target()
            if cur is not None and obj is cur:
                self.cancel()
            return False

        if ev_type == QEvent.Type.Enter:
            resolved = self._resolve_extended_widget(obj)
            if resolved is not None:
                target, _desc = resolved
                if self._current_target() is not target:
                    self._arm(target, QCursor.pos())
            else:
                if self._current_target() is not None and obj is not self._current_target():
                    self.cancel()
            return False

        if ev_type == QEvent.Type.MouseMove:
            resolved = self._resolve_extended_widget(obj)
            if resolved is None:
                return False
            target, _desc = resolved
            gpos = QCursor.pos()
            if self._current_target() is not target:
                self._arm(target, gpos)
            elif self._anchor_global is not None:
                dx = gpos.x() - self._anchor_global.x()
                dy = gpos.y() - self._anchor_global.y()
                if dx * dx + dy * dy > _MOVE_TOLERANCE_PX * _MOVE_TOLERANCE_PX:
                    self._arm(target, gpos)
            return False

        if ev_type == QEvent.Type.ToolTip:
            resolved = self._resolve_extended_widget(obj)
            if resolved is None:
                return False
            target, _desc = resolved
            gpos = event.globalPos() if isinstance(event, QHelpEvent) else QCursor.pos()
            if (
                self._current_target() is not target
                or (not self._timer.isActive() and not self._upgraded_for_current)
            ):
                self._arm(target, gpos)
            # Let Qt show the normal quick short tooltip at 0.25 s!
            return False

        return False


def install_extended_tooltips(
    app: QApplication,
    *,
    delay_ms: int = EXTENDED_TOOLTIP_DELAY_MS,
) -> ExtendedTooltipFilter:
    """Install a single global :class:`ExtendedTooltipFilter` on ``app`` (idempotent)."""
    existing = getattr(app, "_pedro_extended_tooltip_filter", None)
    if isinstance(existing, ExtendedTooltipFilter):
        return existing
    flt = ExtendedTooltipFilter(app, delay_ms=delay_ms)
    app.installEventFilter(flt)
    app._pedro_extended_tooltip_filter = flt  # type: ignore[attr-defined]
    return flt
