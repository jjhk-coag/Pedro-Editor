"""Tests for v0.3.0-m19: uncrushed compact View ribbon & audited icon buttons."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QStyle, QToolButton

from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.preferences import ThemeMode
from pedro_editor.ui.theme import (
    TOOLTIP_WAKEUP_DELAY_MS,
    FastTooltipProxyStyle,
    apply_theme,
    build_stylesheet,
)
from pedro_editor.ui.viewer.canvas import ViewerMode
from pedro_editor.ui.viewer.viewer_tab import _DockTitleBar
from tests.fixtures.pdf_factory import create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _effective_icon_padding_px(btn: QToolButton) -> tuple[float, float]:
    """Derive effective horizontal/vertical QSS padding from Qt's icon-only ``sizeHint()``.

    Under Qt's stylesheet style with a 1 px border on each side and 3 px internal
    QToolButton margin, ``sizeHint = iconSize + 2 * padding + 5``.
    """
    sh = btn.sizeHint()
    ic = btn.iconSize()
    pad_h = (sh.width() - ic.width() - 5) / 2.0
    pad_v = (sh.height() - ic.height() - 5) / 2.0
    return (pad_h, pad_v)


def _assert_crisp_icon_pixmap(btn: QToolButton, min_px: int) -> None:
    ic = btn.icon()
    assert not ic.isNull()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Disabled):
        pm = ic.pixmap(btn.iconSize(), mode)
        assert not pm.isNull()
        dpr = pm.devicePixelRatio() or 1.0
        assert pm.width() / dpr >= min_px
        assert pm.height() / dpr >= min_px
        img = pm.toImage()
        has_visible_pixel = any(
            img.pixelColor(x, y).alpha() > 0
            for x in range(img.width())
            for y in range(img.height())
        )
        assert has_visible_pixel


def test_theme_compact_icon_qss_and_invariants(qapp: QApplication) -> None:
    """Dark & Light QSS define compactIcon padding <= 3 px with full state parity & invariants."""
    for eff in ("dark", "light"):
        qss = build_stylesheet(eff)  # type: ignore[arg-type]
        assert "opacity:" not in qss
        assert f"chevron_{eff}_up.png" in qss
        assert f"chevron_{eff}_down.png" in qss
        assert "QDockWidget::close-button" in qss
        assert "QDockWidget::float-button" in qss

        # Compact icon rule + full interactive state parity
        assert 'QToolButton[compactIcon="true"]' in qss
        assert 'QToolButton[compactIcon="true"]:hover' in qss
        assert 'QToolButton[compactIcon="true"]:pressed' in qss
        assert 'QToolButton[compactIcon="true"]:checked' in qss
        assert 'QToolButton[compactIcon="true"]:disabled' in qss
        assert 'QToolButton[compactIcon="true"]:disabled:hover' in qss

        # Verify padding inside the compactIcon block is <= 3 px
        m = re.search(
            r'QToolButton\[compactIcon="true"\][^{]*\{([^}]*)\}',
            qss,
            flags=re.DOTALL,
        )
        assert m is not None
        pad_match = re.search(r"padding\s*:\s*(\d+)px", m.group(1))
        assert pad_match is not None
        assert int(pad_match.group(1)) <= 3

        # dockTitleBtn comes after compactIcon so dock buttons preserve transparent/0px chrome
        assert qss.index('QToolButton[compactIcon="true"]') < qss.index(
            'QToolButton[dockTitleBtn="true"]'
        )

    # apply_theme() preserves FastTooltipProxyStyle without nested QStyleSheetStyle wrapping
    apply_theme(qapp, ThemeMode.DARK)
    first_style_cls = qapp.style().metaObject().className()
    apply_theme(qapp, ThemeMode.LIGHT)
    apply_theme(qapp, ThemeMode.DARK)
    assert getattr(qapp, "_pedro_proxy_style_installed", False) is True
    assert not isinstance(qapp.style(), FastTooltipProxyStyle)
    assert first_style_cls == "QStyleSheetStyle"
    assert qapp.style().metaObject().className() == "QStyleSheetStyle"
    assert (
        qapp.style().styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay)
        == TOOLTIP_WAKEUP_DELAY_MS
    )


@pytest.mark.parametrize("theme_mode", [ThemeMode.DARK, ThemeMode.LIGHT])
def test_compact_view_ribbon_buttons_size_padding_and_pixmaps(
    qapp: QApplication, tmp_path: Path, theme_mode: ThemeMode
) -> None:
    """All compact View group buttons + panel toggles are >= 28x28, 18x18 icon, padding <= 3 px."""
    pdf_path = create_multipage_pdf(tmp_path / f"view_{theme_mode.value}.pdf", num_pages=2)
    qs = QSettings(str(tmp_path / f"view_{theme_mode.value}.ini"), QSettings.Format.IniFormat)
    win = MainWindow(lang="pl", settings=qs)
    try:
        win.resize(1360, 840)
        win.set_theme_mode(theme_mode)
        win.show()
        qapp.processEvents()
        tab = win._viewer_tab
        tab.open_document(pdf_path)

        # Ensure all 3 ribbon pages that host _make_compact_view_group are laid out
        for idx in (0, 1, 2):
            win._ribbon.setCurrentIndex(idx)
            qapp.processEvents()

        view_action_keys = {
            "view_zoom_out",
            "view_zoom_in",
            "view_zoom_100",
            "viewer_fit_width",
            "viewer_fit_page",
            "view_rotate_left",
            "view_rotate_right",
        }
        compact_view_btns = [
            btn
            for btn, _ic, tk in tab._synced_action_buttons
            if tk in view_action_keys
        ]
        # 7 buttons x 3 ribbon pages (Główne, Komentarze, Pomiary) = 21 buttons
        assert len(compact_view_btns) == 21

        all_view_btns = [*compact_view_btns, tab._toggle_thumbs_btn, tab._toggle_props_btn]
        for btn in all_view_btns:
            assert btn.property("compactIcon") is True
            assert btn.width() >= 28 and btn.height() >= 28
            assert btn.iconSize().width() >= 18 and btn.iconSize().height() >= 18
            pad_h, pad_v = _effective_icon_padding_px(btn)
            assert pad_h <= 3.0 and pad_v <= 3.0
            sh = btn.sizeHint()
            assert btn.width() >= sh.width() and btn.height() >= sh.height()
            _assert_crisp_icon_pixmap(btn, 18)
    finally:
        win._viewer_tab.close_all_documents(prompt=False)
        win.close()


def test_all_audited_compact_icon_buttons_uncrushed(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Every audited compact button in viewer_tab & thumbnails uses compactIcon without crushing."""
    pdf_path = create_multipage_pdf(tmp_path / "audit_compact.pdf", num_pages=2)
    qs = QSettings(str(tmp_path / "audit_compact.ini"), QSettings.Format.IniFormat)
    win = MainWindow(lang="pl", settings=qs)
    try:
        win.resize(1360, 840)
        win.set_theme_mode(ThemeMode.DARK)
        win.show()
        qapp.processEvents()
        tab = win._viewer_tab
        tab.open_document(pdf_path)
        tab.set_properties_visible(True)
        for idx in (0, 1, 2, 3):
            win._ribbon.setCurrentIndex(idx)
            qapp.processEvents()

        # 1. All 9 Drawing paint buttons
        paint_modes = (
            ViewerMode.PENCIL,
            ViewerMode.PEN,
            ViewerMode.FINELINER,
            ViewerMode.BRUSH,
            ViewerMode.CRAYON,
            ViewerMode.WATERCOLOR,
            ViewerMode.MARKER,
            ViewerMode.SPRAY,
            ViewerMode.ERASER,
        )
        for mode in paint_modes:
            btn = tab._mode_buttons[mode]
            assert btn.property("compactIcon") is True
            assert btn.width() >= 28 and btn.height() >= 28
            assert btn.iconSize().width() >= 18 and btn.iconSize().height() >= 18
            pad_h, pad_v = _effective_icon_padding_px(btn)
            assert pad_h <= 3.0 and pad_v <= 3.0
            assert btn.width() >= btn.sizeHint().width()
            assert btn.height() >= btn.sizeHint().height()
            _assert_crisp_icon_pixmap(btn, 18)

        # 2. Compact annotation/shape ribbon icon buttons
        for btn in (
            tab._mode_buttons[ViewerMode.TEXT],
            tab._mode_buttons[ViewerMode.HIGHLIGHT],
            tab._mode_buttons[ViewerMode.LINE],
            tab._shapes_btn,
            tab._custom_shapes_btn,
            tab._shape_dim_btn,
        ):
            assert btn.property("compactIcon") is True
            assert btn.width() >= 28 and btn.height() >= 28
            assert btn.iconSize().width() >= 18 and btn.iconSize().height() >= 18
            _assert_crisp_icon_pixmap(btn, 18)

        # 3. New doc tab button (+), thumbnails close, props close
        assert tab._new_doc_tab_btn.property("compactIcon") is True
        assert tab._new_doc_tab_btn.width() >= 24 and tab._new_doc_tab_btn.height() >= 24
        assert tab._new_doc_tab_btn.iconSize().width() >= 16
        assert "padding" not in tab._new_doc_tab_btn.styleSheet()
        pad_h, pad_v = _effective_icon_padding_px(tab._new_doc_tab_btn)
        assert pad_h <= 3.0 and pad_v <= 3.0
        assert tab._new_doc_tab_btn.width() >= tab._new_doc_tab_btn.sizeHint().width()
        _assert_crisp_icon_pixmap(tab._new_doc_tab_btn, 16)

        for close_btn in (tab._thumbnails._close_btn, tab._props_close_btn):
            assert close_btn.property("compactIcon") is True
            assert close_btn.minimumWidth() >= 24 and close_btn.minimumHeight() >= 24
            # With padding: 2px and 1px border (6px total chrome), inner rect is >= 18x18
            assert close_btn.minimumWidth() - 6 >= 18
            assert close_btn.minimumHeight() - 6 >= 18

        # 4. Dock titlebar float/close buttons preserve dockTitleBtn + compactIcon
        for dock in (tab._thumbs_dock, tab._props_dock, tab._objects_dock):
            tb = dock.titleBarWidget()
            assert isinstance(tb, _DockTitleBar)
            for dbtn in (tb._float_btn, tb._close_btn):
                assert dbtn.property("compactIcon") is True
                assert dbtn.property("dockTitleBtn") is True
                assert dbtn.width() >= 24 and dbtn.height() >= 24
                assert dbtn.iconSize().width() >= 14
                pad_h, pad_v = _effective_icon_padding_px(dbtn)
                assert pad_h <= 3.0 and pad_v <= 3.0
                assert dbtn.width() >= dbtn.sizeHint().width()
                _assert_crisp_icon_pixmap(dbtn, 14)

        # 5. LabelStyleEditorGroup & annotation typography compact buttons
        for grp in (tab._meas_label_style_group, tab._annot_label_style_group):
            for cbtn in (
                grp.border_color_reset_btn,
                grp.text_color_reset_btn,
                grp.bold_btn,
                grp.italic_btn,
                grp.rotation_reset_btn,
            ):
                assert cbtn.property("compactIcon") is True
                assert cbtn.minimumWidth() >= 26 and cbtn.minimumHeight() >= 26
                assert "padding" not in cbtn.styleSheet()

        for abtn in (
            tab._annot_bold_btn,
            tab._annot_italic_btn,
            tab._annot_underline_btn,
            tab._annot_underline_color_btn,
        ):
            assert abtn.property("compactIcon") is True
            assert abtn.minimumWidth() >= 26 and abtn.minimumHeight() >= 26

        pad_h, pad_v = _effective_icon_padding_px(tab._annot_underline_color_btn)
        assert pad_h <= 3.0 and pad_v <= 3.0
        assert tab._annot_underline_color_btn.minimumWidth() >= (
            tab._annot_underline_color_btn.sizeHint().width()
        )
        _assert_crisp_icon_pixmap(tab._annot_underline_color_btn, 16)

        # 6. Status bar page-nav and zoom buttons
        for sbtn in (
            tab._first_page_btn,
            tab._last_page_btn,
            tab._status_zoom_out_btn,
            tab._status_zoom_in_btn,
        ):
            assert sbtn.property("compactIcon") is True
            assert sbtn.width() >= 24 and sbtn.height() >= 24
            assert sbtn.iconSize().width() >= 14
            pad_h, pad_v = _effective_icon_padding_px(sbtn)
            assert pad_h <= 3.0 and pad_v <= 3.0
            assert sbtn.width() >= sbtn.sizeHint().width()
            _assert_crisp_icon_pixmap(sbtn, 14)

        for pbtn in (tab._prev_btn, tab._next_btn):
            assert pbtn.property("compactIcon") is True
            assert pbtn.width() >= 24 and pbtn.height() >= 24
            assert pbtn.width() >= pbtn.sizeHint().width()

        # 7. Anti-regression sweep: ZERO crushed fixed-size icon QToolButtons in viewer or ribbon
        roots = [tab, *(win._ribbon.widget(i) for i in range(win._ribbon.count()))]
        for root in roots:
            for btn in root.findChildren(QToolButton):
                if (
                    btn.maximumWidth() <= 40
                    and not btn.icon().isNull()
                    and not btn.styleSheet()
                ):
                    assert btn.property("compactIcon") is True, (
                        f"Fixed-size icon QToolButton missing compactIcon=True: "
                        f"text={btn.text()!r}, tip={btn.toolTip()!r}"
                    )
                    sh = btn.sizeHint()
                    assert btn.minimumWidth() >= sh.width(), (
                        f"Crushed width on {btn.text()!r}: "
                        f"min={btn.minimumWidth()} < sh={sh.width()}"
                    )
                    assert btn.minimumHeight() >= sh.height(), (
                        f"Crushed height on {btn.text()!r}: "
                        f"min={btn.minimumHeight()} < sh={sh.height()}"
                    )
    finally:
        win._viewer_tab.close_all_documents(prompt=False)
        win.close()
