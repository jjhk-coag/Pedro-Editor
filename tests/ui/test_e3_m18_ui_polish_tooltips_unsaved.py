"""UI polish tests for v0.3.0-m18: tooltips, disabled UI, stamp split, drawing strip, unsaved."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QCloseEvent, QHelpEvent, QIcon, QWheelEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QStyle, QToolTip

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    Point2D,
    ScaleCalibration,
)
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.color_picker_widget import DEFAULT_RECENT_COLORS
from pedro_editor.ui.extended_tooltips import (
    EXTENDED_TOOLTIP_DELAY_MS,
    ExtendedTooltipFilter,
    format_extended_tooltip_html,
)
from pedro_editor.ui.i18n import tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.preferences import AppPreferences
from pedro_editor.ui.theme import (
    TOOLTIP_WAKEUP_DELAY_MS,
    FastTooltipProxyStyle,
    FocusOnlyWheelFilter,
    build_stylesheet,
)
from pedro_editor.ui.viewer import PdfViewerTab, ViewerMode
from tests.fixtures.pdf_factory import create_large_format_a0_pdf, create_multipage_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def test_extended_tooltips_2s_upgrade_and_pl_en_coverage(qapp: QApplication) -> None:
    """Global ExtendedTooltipFilter upgrades short tips at 2.0 s and covers all UI groups."""
    win = MainWindow(lang="pl")
    try:
        flt = getattr(qapp, "_pedro_extended_tooltip_filter", None)
        assert isinstance(flt, ExtendedTooltipFilter)
        assert flt.delay_ms == EXTENDED_TOOLTIP_DELAY_MS == 2000

        style = FastTooltipProxyStyle()
        assert (
            style.styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay, None, win._qat_open_btn)
            == TOOLTIP_WAKEUP_DELAY_MS
            == 250
        )

        # Rich HTML formatting preserves title, shortcut, divider, description, and disabled note
        card = format_extended_tooltip_html(
            "Kopiuj",
            "Kopiuje zaznaczone obiekty.",
            shortcut="Ctrl+C",
            disabled_reason="(Niedostępne: najpierw zaznacz element)",
            dark=True,
        )
        assert "Kopiuj" in card
        assert "Ctrl+C" in card
        assert "Kopiuje zaznaczone obiekty." in card
        assert "Niedostępne" in card
        assert "<hr" in card

        # Fast-timer upgrade test on a real button
        test_btn = QPushButton("Test")
        test_btn.setToolTip("Kopiuj (Ctrl+C)")
        test_btn.setProperty("extendedTooltip", "Kopiuje zaznaczone obiekty.")
        test_btn.resize(80, 28)
        test_btn.show()
        qapp.processEvents()

        fast_flt = ExtendedTooltipFilter(delay_ms=25)
        test_btn.installEventFilter(fast_flt)
        ev_tip = QHelpEvent(
            QEvent.Type.ToolTip, QPoint(10, 10), test_btn.mapToGlobal(QPoint(10, 10))
        )
        assert fast_flt.eventFilter(test_btn, ev_tip) is False
        assert fast_flt._timer.isActive() is True
        # Fire timeout directly to verify deterministic upgrade
        fast_flt._on_timeout()
        assert fast_flt._upgraded_for_current is True
        assert "Kopiuje zaznaczone obiekty." in QToolTip.text()

        # Leave cancels pending timer cleanly
        fast_flt.eventFilter(test_btn, ev_tip)
        assert fast_flt._timer.isActive() is True
        fast_flt.eventFilter(test_btn, QEvent(QEvent.Type.Leave))
        assert fast_flt._timer.isActive() is False
        QToolTip.hideText()
        test_btn.close()

        # Verify extendedTooltip is wired across Ribbon, QAT, Status, Backstage, and Processing
        tab = win._viewer_tab
        widgets_to_check = [
            win._file_btn,
            win._qat_open_btn,
            win._qat_save_btn,
            win._qat_print_btn,
            win._qat_undo_btn,
            win._qat_redo_btn,
            win._theme_combo,
            win._shortcuts_btn,
            win._lang_combo,
            win._proc_back_btn,
            win._proc_open_btn,
            win._proc_new_btn,
            win._use_open_pdf_btn,
            *win._proc_tool_buttons.values(),
            win._backstage._back_btn,
            win._backstage._nav_open_btn,
            win._backstage._save_btn,
            win._backstage._print_btn,
            win._backstage._close_doc_btn,
            win._backstage._close_all_btn,
            tab._mode_buttons[ViewerMode.SELECT],
            tab._mode_buttons[ViewerMode.DISTANCE],
            tab._mode_buttons[ViewerMode.STAMP],
            tab._mode_buttons[ViewerMode.LINE],
            tab._mode_buttons[ViewerMode.PENCIL],
            tab._flatten_item_comment_btn,
            tab._flatten_item_measure_btn,
            tab._v_zoom_in_btn,
            tab._v_objects_btn,
            tab._zoom_slider,
            tab._first_page_btn,
            tab._new_doc_tab_btn,
            tab._brush_size_spin,
            tab._brush_opacity_spin,
        ]
        pl_tips = {}
        for w in widgets_to_check:
            ext = w.property("extendedTooltip")
            assert isinstance(ext, str) and len(ext.strip()) >= 12, (
                f"Missing extendedTooltip on {type(w).__name__} ({w.objectName()})"
            )
            pl_tips[id(w)] = ext

        win.set_language("en")
        for w in widgets_to_check:
            en_ext = w.property("extendedTooltip")
            assert isinstance(en_ext, str) and len(en_ext.strip()) >= 12
            assert en_ext != pl_tips[id(w)]
    finally:
        win.close()


def test_disabled_icons_qss_rules_and_unavailable_actions_audit(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Disabled icons use ~35% greyed alpha; QSS has zero opacity: and disables hover on menus."""
    _ = qapp
    # 1. Icons populate QIcon.Mode.Disabled with greyed ~35%-alpha pixmap
    for dark in (False, True):
        for name in ("copy", "save", "print", "undo", "trash", "flatten_item", "stamp"):
            ic = get_icon(name, dark=dark, size=20)
            pm_norm = ic.pixmap(20, QIcon.Mode.Normal)
            pm_dis = ic.pixmap(20, QIcon.Mode.Disabled)
            assert not pm_norm.isNull()
            assert not pm_dis.isNull()
            img_n = pm_norm.toImage()
            img_d = pm_dis.toImage()
            max_alpha_n = max(
                img_n.pixelColor(x, y).alpha()
                for x in range(img_n.width())
                for y in range(img_n.height())
            )
            max_alpha_d = max(
                img_d.pixelColor(x, y).alpha()
                for x in range(img_d.width())
                for y in range(img_d.height())
            )
            assert max_alpha_n >= 200
            assert 40 <= max_alpha_d <= 105

    # 2. QSS has explicit Dark & Light disabled rules and ZERO broken CSS opacity:
    for eff in ("dark", "light"):
        qss = build_stylesheet(eff)  # type: ignore[arg-type]
        assert "opacity:" not in qss
        assert "QMenu::item:disabled" in qss
        assert "QMenu::item:disabled:selected" in qss
        assert "QPushButton:disabled, QToolButton:disabled" in qss
        assert 'QToolButton[ribbonLarge="true"]:disabled' in qss
        assert 'QToolButton[ribbonCompact="true"]:disabled' in qss
        assert 'QToolButton[qatButton="true"]:disabled' in qss
        assert 'QPushButton[backstageNav="true"]:disabled' in qss
        assert "QSpinBox:disabled" in qss
        assert "QComboBox:disabled" in qss
        assert "QCheckBox:disabled" in qss
        assert "QLabel:disabled" in qss

    # 3. Audit unavailable actions when no document is open vs selected vs locked
    pdf1 = create_multipage_pdf(tmp_path / "audit1.pdf", num_pages=2)
    pdf2 = create_multipage_pdf(tmp_path / "audit2.pdf", num_pages=1)
    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        # No document open -> Save, Print, Undo, Redo, Flatten, Zoom, Backstage actions disabled
        assert win._qat_save_btn.isEnabled() is False
        assert win._qat_print_btn.isEnabled() is False
        assert win._qat_undo_btn.isEnabled() is False
        assert win._qat_redo_btn.isEnabled() is False
        assert tr("disabled_reason_prefix", "pl") in win._qat_save_btn.toolTip()
        assert tab._flatten_item_comment_btn.isEnabled() is False
        assert tab._flatten_item_measure_btn.isEnabled() is False
        assert tab._v_zoom_in_btn.isEnabled() is False
        assert tab._zoom_slider.isEnabled() is False

        win.open_backstage(0)
        for bs_btn in (
            win._backstage._save_btn,
            win._backstage._save_as_btn,
            win._backstage._print_btn,
            win._backstage._close_doc_btn,
            win._backstage._close_all_btn,
        ):
            assert bs_btn.isEnabled() is False
            assert tr("disabled_reason_prefix", "pl") in bs_btn.toolTip()
        win.close_backstage()

        # Open doc -> Save/Print/Zoom enabled, selection-only actions remain disabled
        tab.open_document(pdf1)
        assert win._qat_save_btn.isEnabled() is True
        assert win._qat_print_btn.isEnabled() is True
        assert tab._v_zoom_in_btn.isEnabled() is True
        copy_btns = [b for b, _ic, tk in tab._synced_action_buttons if tk == "viewer_copy"]
        assert len(copy_btns) == 4
        assert all(not b.isEnabled() for b in copy_btns)

        # Add + select annotation -> Copy/Duplicate/Delete/Flatten/Undo become enabled
        a_uid = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.RECT,
                x=40,
                y=40,
                width=120,
                height=60,
            )
        )
        tab._canvas.select_overlay("annotation", a_uid)
        assert all(b.isEnabled() for b in copy_btns)
        assert tab._flatten_item_comment_btn.isEnabled() is True
        assert win._qat_undo_btn.isEnabled() is True

        # PPM menu includes Paste and Flatten Element with clear disabled states when empty
        empty_menu = tab._build_context_menu([])
        act_texts = [a.text() for a in empty_menu.actions() if a.text()]
        assert tr("viewer_paste", "pl") in act_texts
        assert tr("viewer_flatten_item", "pl") in act_texts
        flat_act = next(
            a for a in empty_menu.actions() if a.text() == tr("viewer_flatten_item", "pl")
        )
        assert flat_act.isEnabled() is False
        assert tr("disabled_reason_prefix", "pl") in flat_act.toolTip()

        # Switching to second clean tab updates QAT Undo back to disabled!
        tab.open_document(pdf2)
        assert win._qat_undo_btn.isEnabled() is False
        tab.switch_document_tab(0)
        assert win._qat_undo_btn.isEnabled() is True
    finally:
        win._viewer_tab.close_all_documents(prompt=False)
        win.close()


def test_stamp_split_button_drawing_strip_and_single_back_arrow(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Stamp split-button, Drawing strip recent colors + alignment, and single Backstage arrow."""
    # 1. Item 9: Single back arrow on bs_back (icon provides arrow; text has no '←')
    assert tr("bs_back", "pl") == "Wróć"
    assert tr("bs_back", "en") == "Back"
    assert "←" not in tr("bs_back", "pl")
    assert "←" not in tr("bs_back", "en")

    # 2. Item 7: Clean QToolButton::menu-button & ::menu-arrow QSS rules
    for eff in ("dark", "light"):
        qss = build_stylesheet(eff)  # type: ignore[arg-type]
        assert "QToolButton::menu-button" in qss
        assert "QToolButton::menu-arrow" in qss
        assert f"chevron_{eff}_down.png" in qss
        assert 'QToolButton[ribbonLarge="true"][popupMode="1"]' in qss

    qs = QSettings(str(tmp_path / "polish.ini"), QSettings.Format.IniFormat)
    win = MainWindow(lang="pl", settings=qs)
    try:
        win.resize(1360, 840)
        win.show()
        qapp.processEvents()
        tab = win._viewer_tab

        # Backstage back button has crisp SVG icon and single-arrow-free label
        assert win._backstage._back_btn.text() == "Wróć"
        assert not win._backstage._back_btn.icon().isNull()

        # Stamp split buttons have generous width so dropdown chevron never overlaps label
        assert tab._quick_stamp_btn.minimumWidth() >= 76
        assert tab._stamp_ribbon_btn.minimumWidth() >= 76

        # Switch to Comment ribbon to inspect Drawing strip geometry & Recent Colors
        win._ribbon.setCurrentIndex(1)
        qapp.processEvents()

        strip = tab._recent_colors_strip
        assert strip.title_label.text() == "Ostatnie kolory"
        assert len(strip.swatch_buttons) == 4
        assert all(b.width() == 18 and b.height() == 18 for b in strip.swatch_buttons)
        assert strip.swatch_colors == DEFAULT_RECENT_COLORS

        # Live PL -> EN retranslation updates Recent Colors title
        win.set_language("en")
        assert strip.title_label.text() == "Recent colors"
        win.set_language("pl")

        # Clicking a recent color swatch updates DualColorControl & paint color
        strip.swatch_buttons[2].click()  # "#059669"
        r, g, b = tab._brush_dual_color.active_color
        assert g > r and g > b

        # Updating AppPreferences live-syncs RecentColorsStrip
        prefs = AppPreferences(settings=qs)
        prefs.add_recent_color("#FF6600")
        strip.refresh()
        assert strip.swatch_colors[0] == "#FF6600"

        # Alignment check: Grubość tightly paired with size spin; Krycie tightly paired with opacity
        size_lbl_geo = tab._brush_size_lbl.geometry()
        size_spin_geo = tab._brush_size_spin.geometry()
        op_lbl_geo = tab._brush_opacity_lbl.geometry()
        op_spin_geo = tab._brush_opacity_spin.geometry()
        gap_size = size_spin_geo.left() - size_lbl_geo.right()
        gap_op = op_spin_geo.left() - op_lbl_geo.right()
        assert 0 <= gap_size <= 12
        assert 0 <= gap_op <= 12
        assert size_spin_geo.left() == op_spin_geo.left()
        assert size_spin_geo.width() == op_spin_geo.width()
        assert not size_spin_geo.intersects(op_spin_geo)
        assert not size_lbl_geo.intersects(size_spin_geo)
        assert not op_lbl_geo.intersects(op_spin_geo)
    finally:
        win._viewer_tab.close_all_documents(prompt=False)
        win.close()


def test_label_rotation_ui_spinbox_reset_and_wheel_filter(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Item 2 UI: Label rotation spinbox + 0° reset button in measurement/line modes only."""
    pdf = create_large_format_a0_pdf(tmp_path / "rot_ui.pdf")
    tab = PdfViewerTab(lang="pl")
    try:
        tab.open_document(pdf)
        cal = ScaleCalibration.from_ratio(50.0)
        m_uid = tab.add_measurement(
            MeasurementSpec(
                page_number=1,
                kind=MeasurementKind.DISTANCE,
                points=(Point2D(80, 120), Point2D(320, 120)),
                unit=MeasureUnit.M,
                calibration=cal,
            )
        )
        a_line = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.LINE,
                points=(Point2D(80, 220), Point2D(320, 220)),
                text="Opis linii",
            )
        )
        a_text = tab.add_annotation(
            AnnotationSpec(
                page_number=1,
                kind=AnnotationKind.TEXT,
                x=80,
                y=300,
                width=160,
                height=44,
                text="Ramka",
            )
        )

        # Measurement mode: rotation spinbox & 0° reset visible and obey FocusOnlyWheelFilter
        tab.edit_element("measurement", m_uid)
        m_grp = tab._meas_label_style_group
        assert m_grp.rotation_spin.isHidden() is False
        assert m_grp.rotation_spin.minimum() == pytest.approx(-180.0)
        assert m_grp.rotation_spin.maximum() == pytest.approx(180.0)
        assert m_grp.rotation_spin.focusPolicy() == Qt.FocusPolicy.StrongFocus
        assert m_grp.rotation_reset_btn.isEnabled() is False

        wheel_filter = FocusOnlyWheelFilter()
        wheel_ev = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        assert wheel_filter.eventFilter(m_grp.rotation_spin, wheel_ev) is True

        m_grp.rotation_spin.setValue(35.0)
        assert m_grp.rotation_reset_btn.isEnabled() is True
        assert tab.session.get_measurement(m_uid).spec.label_style.rotation == pytest.approx(35.0)

        # Copy/Paste Style transfers LabelStyle.rotation cleanly to line annotation
        tab._canvas.select_overlay("measurement", m_uid)
        assert tab.copy_style_from_selected() is True
        tab._canvas.select_overlay("annotation", a_line)
        assert tab.paste_style_to_selected() == 1
        assert tab.session.get_annotation(a_line).spec.label_style.rotation == pytest.approx(35.0)

        tab.edit_element("measurement", m_uid)
        m_grp.rotation_reset_btn.click()
        assert m_grp.rotation_spin.value() == pytest.approx(0.0)
        assert m_grp.rotation_reset_btn.isEnabled() is False
        assert tab.session.get_measurement(m_uid).spec.label_style.rotation == pytest.approx(0.0)

        # Line caption mode: rotation controls visible and edit LabelStyle.rotation directly
        tab.edit_element("annotation", a_line)
        assert tab._annot_label_style_group.rotation_spin.isHidden() is False
        tab._annot_label_style_group.rotation_spin.setValue(-45.0)
        assert tab.session.get_annotation(a_line).spec.label_style.rotation == pytest.approx(-45.0)

        # Text box mode: rotation controls hidden
        tab.edit_element("annotation", a_text)
        assert tab._annot_label_style_group._rotation_row.isHidden() is True
        assert tab._annot_label_style_group.rotation_spin.isVisible() is False
    finally:
        tab.close_all_documents(prompt=False)
        tab.close()


def test_unsaved_changes_confirmation_dialog_and_window_title_sync(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unsaved dialog guards tab close, Backstage close, and MainWindow.closeEvent cleanly."""
    _ = qapp
    pdf1 = create_multipage_pdf(tmp_path / "dirty_a.pdf", num_pages=2)
    pdf2 = create_multipage_pdf(tmp_path / "dirty_b.pdf", num_pages=1)
    saved_out = tmp_path / "dirty_a_saved.pdf"

    win = MainWindow(lang="pl")
    try:
        tab = win._viewer_tab
        assert win.windowTitle() == tr("app_title", "pl")

        # Open doc1 -> clean title includes filename without '*'
        tab.open_document(pdf1)
        assert pdf1.name in win.windowTitle()
        assert f"{pdf1.name}*" not in win.windowTitle()

        # Clean doc closes without prompting!
        prompt_calls: list[list[str]] = []

        def _spy_prompt(names: list[str]) -> str:
            prompt_calls.append(list(names))
            return "cancel"

        monkeypatch.setattr(tab, "_prompt_unsaved_dialog", _spy_prompt)
        assert tab.close_tab(0, prompt=True) is True
        assert prompt_calls == []
        assert win.windowTitle() == tr("app_title", "pl")

        # Reopen doc1 and make it dirty -> title shows '*'
        tab.open_document(pdf1)
        tab.rotate_current_page(90)
        assert tab.session.is_dirty is True
        assert f"{pdf1.name}*" in win.windowTitle()

        # 1) Cancel on close_tab keeps document open
        assert tab.close_tab(0, prompt=True) is False
        assert prompt_calls == [[pdf1.name]]
        assert tab.open_document_count == 1

        # 2) Cancel on MainWindow.closeEvent calls event.ignore()
        ev = QCloseEvent()
        win.closeEvent(ev)
        assert ev.isAccepted() is False
        assert tab.open_document_count == 1

        # 3) Save choice with cancelled QFileDialog aborts closing!
        monkeypatch.setattr(tab, "_prompt_unsaved_dialog", lambda _names: "save")
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *_args, **_kw: ("", "")
        )
        assert tab.close_tab(0, prompt=True) is False
        assert tab.open_document_count == 1

        # 4) Save choice with valid output path saves PDF, clears dirty, and closes!
        monkeypatch.setattr(
            QFileDialog,
            "getSaveFileName",
            lambda *_args, **_kw: (str(saved_out), "PDF"),
        )
        assert tab.close_tab(0, prompt=True) is True
        assert saved_out.is_file()
        assert tab.open_document_count == 0

        # 5) Backstage Close All with 2 dirty tabs lists both; Discard closes both cleanly
        tab.open_document(pdf1)
        tab.rotate_current_page(90)
        tab.open_document(pdf2)
        tab.rotate_current_page(90)
        seen_multi: list[list[str]] = []

        def _discard_multi(names: list[str]) -> str:
            seen_multi.append(list(names))
            return "discard"

        monkeypatch.setattr(tab, "_prompt_unsaved_dialog", _discard_multi)
        win._on_backstage_close_all()
        assert seen_multi == [[pdf1.name, pdf2.name]]
        assert tab.open_document_count == 0

        # 6) Programmatic close_all_documents() (prompt=False default) NEVER prompts
        tab.open_document(pdf1)
        tab.rotate_current_page(90)
        should_not_call: list[object] = []
        monkeypatch.setattr(
            tab, "_prompt_unsaved_dialog", lambda names: should_not_call.append(names) or "cancel"
        )
        assert tab.close_all_documents() is True
        assert should_not_call == []
        assert tab.open_document_count == 0
    finally:
        win._viewer_tab.close_all_documents(prompt=False)
        win.close()
