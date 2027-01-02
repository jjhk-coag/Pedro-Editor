"""Minimal bilingual (EN/PL) PySide6 desktop window for Pedro-Editor MVP."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core import (
    BlankDetectionConfig,
    CompressionConfig,
    CompressionPreset,
    FlattenConfig,
    FlattenMode,
    ImagesToPdfConfig,
    OperationResult,
    OutputImageFormat,
    PageNumberConfig,
    PageNumberPosition,
    PdfToImagesConfig,
    SplitConfig,
    SplitMode,
    WatermarkConfig,
    apply_page_numbers,
    apply_watermark,
    compress_pdf,
    delete_pages,
    estimate_compressed_size,
    extract_pages,
    flatten_pdf,
    images_to_pdf,
    merge_pdfs,
    pdf_to_images,
    remove_blank_pages,
    reorder_pages,
    rotate_pages,
    split_pdf,
)
from pedro_editor.ui.extended_tooltips import (
    install_extended_tooltips,
    set_extended_tooltip,
)
from pedro_editor.ui.file_backstage import FileBackstageView
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.preferences import AppPreferences, ThemeMode
from pedro_editor.ui.print_dialog import PdfPrintDialog
from pedro_editor.ui.processing_preview import (
    DropFileListWidget,
    DropLineEdit,
    PdfProcessingPreviewPane,
)
from pedro_editor.ui.shortcuts_dialog import ShortcutsDialog
from pedro_editor.ui.theme import PROCESSING_TOOLTIP_DELAY_MS, apply_theme
from pedro_editor.ui.viewer import PdfViewerTab
from pedro_editor.ui.viewer.canvas import extract_dropped_pdf
from pedro_editor.ui.viewer.transform_handles import GridSnapMode
from pedro_editor.ui.worker import CoreTaskWorker


def _wrap_in_scroll_area(widget: QWidget) -> QScrollArea:
    """Wrap a tab widget in a frameless resizable scroll area to avoid inflating min height."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(widget)
    return scroll


def _format_bytes(num_bytes: int) -> str:
    """Format a byte count into a compact human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(size) < 1024.0 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


class MainWindow(QMainWindow):
    """Main desktop window exposing all Pedro-Editor PDF operations."""

    def __init__(
        self,
        lang: str | None = None,
        *,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__()
        self._prefs = AppPreferences(settings=settings)
        initial_lang = lang if lang is not None else self._prefs.get_language()
        self._lang = initial_lang if initial_lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._theme_mode: ThemeMode = self._prefs.get_theme_mode()
        self._dark_theme: bool = False
        self._thread_pool = QThreadPool.globalInstance()
        self._active_worker: CoreTaskWorker | None = None
        self._last_output_dir: Path | None = None
        self._proc_temp_snapshots: list[Path] = []
        self._comp_est_timer = QTimer(self)
        self._comp_est_timer.setSingleShot(True)
        self._comp_est_timer.setInterval(120)
        self._comp_est_timer.timeout.connect(self._update_compression_estimate)

        self._label_bindings: list[tuple[QLabel, str]] = []
        self._button_bindings: list[tuple[QPushButton, str]] = []
        self._button_tooltips: list[tuple[QPushButton, str]] = []
        self._checkbox_bindings: list[tuple[QCheckBox, str]] = []
        self._group_bindings: list[tuple[QGroupBox, str]] = []
        self._placeholder_bindings: list[tuple[QLineEdit, str]] = []
        self._combo_bindings: list[tuple[QComboBox, list[tuple[str, object]]]] = []
        self._action_buttons: list[QPushButton] = []

        self.setMinimumSize(560, 400)
        self.resize(1280, 820)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            install_extended_tooltips(app)
        self._build_ui()
        self._restore_saved_state()
        self._apply_current_theme()
        self._retranslate_ui()
        self._sync_qat_and_title()
        self._set_status_ready()
        QShortcut(QKeySequence("F1"), self, self.show_shortcuts_dialog)
        QShortcut(QKeySequence("F11"), self, self.toggle_fullscreen)
        QShortcut(QKeySequence("Ctrl+P"), self, self.show_print_dialog)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self._on_escape_backstage)

    # ------------------------------------------------------------------
    # i18n helpers
    # ------------------------------------------------------------------

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    def _make_label(self, key: str) -> QLabel:
        lbl = QLabel()
        self._label_bindings.append((lbl, key))
        return lbl

    def _make_button(
        self,
        key: str,
        *,
        tooltip_key: str | None = None,
        is_action: bool = False,
    ) -> QPushButton:
        btn = QPushButton()
        self._button_bindings.append((btn, key))
        if tooltip_key is not None:
            self._button_tooltips.append((btn, tooltip_key))
        if is_action:
            btn.setProperty("primary", True)
            self._action_buttons.append(btn)
        return btn

    def _make_checkbox(self, key: str, *, checked: bool = False) -> QCheckBox:
        cb = QCheckBox()
        cb.setChecked(checked)
        self._checkbox_bindings.append((cb, key))
        return cb

    def _make_group(self, key: str) -> QGroupBox:
        grp = QGroupBox()
        self._group_bindings.append((grp, key))
        return grp

    def _make_line_edit(self, placeholder_key: str | None = None) -> QLineEdit:
        edit = QLineEdit()
        if placeholder_key is not None:
            self._placeholder_bindings.append((edit, placeholder_key))
        return edit

    def _bind_combo(self, combo: QComboBox, items: list[tuple[str, object]]) -> None:
        self._combo_bindings.append((combo, items))

    def set_language(self, lang: str) -> None:
        """Switch UI language at runtime between ``'pl'`` and ``'en'``."""
        target = lang if lang in ("pl", "en") else "en"
        if target == self._lang:
            return
        self._lang = target
        self._prefs.set_language(target)
        idx = self._lang_combo.findData(target)
        if idx >= 0 and self._lang_combo.currentIndex() != idx:
            self._lang_combo.blockSignals(True)
            self._lang_combo.setCurrentIndex(idx)
            self._lang_combo.blockSignals(False)
        self._retranslate_ui()

    def set_theme_mode(self, mode: ThemeMode) -> None:
        """Switch UI color theme between system, light, and dark at runtime."""
        self._theme_mode = mode
        self._prefs.set_theme_mode(mode)
        if hasattr(self, "_theme_combo"):
            idx = self._theme_combo.findData(mode.value)
            if idx >= 0 and self._theme_combo.currentIndex() != idx:
                self._theme_combo.blockSignals(True)
                self._theme_combo.setCurrentIndex(idx)
                self._theme_combo.blockSignals(False)
        self._apply_current_theme()

    def _on_theme_changed(self, _index: int) -> None:
        raw = self._theme_combo.currentData()
        if isinstance(raw, str):
            try:
                self.set_theme_mode(ThemeMode(raw))
            except ValueError:
                self.set_theme_mode(ThemeMode.SYSTEM)

    def _apply_current_theme(self) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            effective = apply_theme(app, self._theme_mode)
            self._dark_theme = effective == "dark"
        else:
            self._dark_theme = self._theme_mode is ThemeMode.DARK
        self._refresh_tab_and_header_icons()
        if hasattr(self, "_proc_preview_pane"):
            self._proc_preview_pane.apply_theme(self._dark_theme)
        if hasattr(self, "_viewer_tab"):
            self._viewer_tab.apply_theme(self._dark_theme)

    def _refresh_tab_and_header_icons(self) -> None:
        dark = self._dark_theme
        tab_icons = (
            "viewer",
            "compress",
            "convert",
            "pages",
            "split_merge",
            "rotate",
            "reorder",
            "flatten",
            "watermark",
        )
        for idx, name in enumerate(tab_icons):
            if idx < self._tabs.count():
                self._tabs.setTabIcon(idx, get_icon(name, dark=dark, size=16))
        if hasattr(self, "_ribbon"):
            for r_idx, r_name in enumerate(
                ("home", "comment_tab", "measure_tab", "view_tab")
            ):
                if r_idx < self._ribbon.count():
                    self._ribbon.setTabIcon(r_idx, get_icon(r_name, dark=dark, size=16))
        if hasattr(self, "_qat_open_btn"):
            self._qat_open_btn.setIcon(get_icon("open", dark=dark, size=16))
            self._qat_save_btn.setIcon(get_icon("save", dark=dark, size=16))
            self._qat_print_btn.setIcon(get_icon("print", dark=dark, size=16))
            self._qat_undo_btn.setIcon(get_icon("undo", dark=dark, size=16))
            self._qat_redo_btn.setIcon(get_icon("redo", dark=dark, size=16))
        if hasattr(self, "_proc_back_btn"):
            self._proc_back_btn.setIcon(get_icon("back_arrow", dark=dark, size=16))
            self._proc_open_btn.setIcon(get_icon("open", dark=dark, size=16))
            self._proc_new_btn.setIcon(get_icon("new_doc", dark=dark, size=16))
        if hasattr(self, "_backstage"):
            self._backstage.apply_theme(dark)
        if hasattr(self, "_proc_tool_buttons"):
            proc_icons = (
                "compress",
                "convert",
                "pages",
                "split_merge",
                "rotate",
                "reorder",
                "flatten",
                "watermark",
            )
            for t_idx, p_name in enumerate(proc_icons):
                btn = self._proc_tool_buttons.get(t_idx + 1)
                if btn is not None:
                    btn.setIcon(get_icon(p_name, dark=dark, size=16))
        if hasattr(self, "_use_open_pdf_btn"):
            self._use_open_pdf_btn.setIcon(get_icon("send_to", dark=dark, size=16))
        if hasattr(self, "_shortcuts_btn"):
            self._shortcuts_btn.setIcon(get_icon("shortcuts", dark=dark, size=16))
        if hasattr(self, "_open_folder_btn"):
            self._open_folder_btn.setIcon(get_icon("folder", dark=dark, size=16))

    def show_print_dialog(self) -> None:
        """Open the PDF Print dialog with live visual preview for the active document."""
        if self._viewer_tab.document_path is None:
            return
        self.close_backstage()
        prepared = self._viewer_tab.prepare_processing_source()
        if prepared is None:
            return
        pdf_path, temp_snap = prepared
        if temp_snap is not None:
            self._proc_temp_snapshots.append(temp_snap)
        dlg = PdfPrintDialog(
            pdf_path,
            current_page_index=self._viewer_tab._current_page_index,
            lang=self._lang,
            parent=self,
        )
        dlg.exec()
        dlg.close_document()

    def show_shortcuts_dialog(self) -> None:
        """Open the localized keyboard shortcuts reference dialog."""
        dialog = ShortcutsDialog(self._lang, self)
        dialog.exec()

    def _restore_saved_state(self) -> None:
        geom = self._prefs.get_window_geometry()
        if geom:
            self.restoreGeometry(geom)
        saved_grid = self._prefs.get_grid_mode()
        if hasattr(self, "_viewer_tab"):
            self._viewer_tab.set_grid_mode(
                GridSnapMode.GLOBAL if saved_grid == "global" else GridSnapMode.OBJECT
            )
            ws_state = self._prefs.get_workspace_state()
            if ws_state:
                self._viewer_tab.restore_workspace_state(ws_state)

    def send_pdf_to_tool(self, tool_key: str, pdf_path: Path) -> None:
        """Pre-fill a batch tool tab with ``pdf_path`` and switch directly to it."""
        src = Path(pdf_path)
        src_str = str(src)
        mapping: dict[str, tuple[int, QLineEdit, QLineEdit | None, str]] = {
            "compress": (1, self._comp_in, self._comp_out, "_compressed.pdf"),
            "convert": (2, self._p2i_in, None, ""),
            "pages": (3, self._pages_in, self._pages_out, "_pages.pdf"),
            "split": (4, self._split_in, None, ""),
            "rotate": (5, self._rot_in, self._rot_out, "_rotated.pdf"),
            "reorder": (6, self._reord_in, self._reord_out, "_reordered.pdf"),
            "flatten": (7, self._flat_in, self._flat_out, "_flattened.pdf"),
            "watermark": (8, self._wm_in, self._wm_out, "_watermarked.pdf"),
        }
        entry = mapping.get(tool_key)
        if entry is None:
            return
        tab_idx, in_edit, out_edit, suffix = entry
        in_edit.setText(src_str)
        if tool_key == "compress":
            self._update_compression_estimate()
        if out_edit is not None and not out_edit.text().strip():
            out_edit.setText(str(src.with_name(f"{src.stem}{suffix}")))
        if tool_key == "watermark" and not self._num_in.text().strip():
            self._num_in.setText(src_str)
        self._active_proc_index = tab_idx
        if hasattr(self, "_proc_tool_buttons") and tab_idx in self._proc_tool_buttons:
            self._proc_tool_buttons[tab_idx].setChecked(True)
        if hasattr(self, "_ribbon"):
            self._ribbon.blockSignals(True)
            self._ribbon.setCurrentIndex(0)
            self._ribbon.blockSignals(False)
        self._main_stack.setCurrentIndex(0)
        self._tabs.setCurrentIndex(tab_idx)

    def _on_ribbon_tab_changed(self, _ribbon_index: int) -> None:
        if self._tabs.currentIndex() != 0:
            self._tabs.setCurrentIndex(0)

    def toggle_fullscreen(self) -> None:
        """Toggle main window fullscreen display mode (F11)."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _on_escape_backstage(self) -> None:
        if hasattr(self, "_main_stack") and self._main_stack.currentIndex() == 1:
            self.close_backstage()
            return
        if hasattr(self, "_viewer_tab"):
            self._viewer_tab._canvas.finish_inline_text_edit()
            self._viewer_tab._canvas.cancel_active_interactions()

    def open_backstage(self, section: int = 0) -> None:
        """Show the PDF-XChange 'File' Backstage view synced with current session state."""
        recents = [Path(p) for p in self._prefs.get_recent_files()]
        self._backstage.set_recent_files(recents)
        self._backstage.set_document_available(self._viewer_tab.document_path is not None)
        self._backstage.set_document_properties(self._viewer_tab.document_properties_dict())
        self._backstage.sync_preferences(
            theme_mode=self._theme_mode,
            lang=self._lang,
            grid_mode=self._viewer_tab.grid_mode.value,
            experimental_native=self._viewer_tab._experimental_native_enabled,
        )
        self._backstage.show_section(section)
        self._main_stack.setCurrentIndex(1)

    def close_backstage(self) -> None:
        """Return from the 'File' Backstage view to the active editor/processing workspace."""
        self._main_stack.setCurrentIndex(0)

    def open_processing_for_current_doc(self, tool_idx: int = 1) -> None:
        """Open PDF Processing Studio pre-loaded with the currently open viewer document."""
        self.close_backstage()
        prepared = self._viewer_tab.prepare_processing_source()
        if prepared is None:
            self.open_processing_standalone(tool_idx)
            return
        src_path, temp_snap = prepared
        if temp_snap is not None:
            self._proc_temp_snapshots.append(temp_snap)
        self._proc_preview_pane.load_pdf(src_path)
        self._select_processing_tool(tool_idx)
        key_map = {
            1: "compress",
            2: "convert",
            3: "pages",
            4: "split",
            5: "rotate",
            6: "reorder",
            7: "flatten",
            8: "watermark",
        }
        self.send_pdf_to_tool(key_map.get(tool_idx, "compress"), src_path)

    def open_processing_standalone(self, tool_idx: int = 1) -> None:
        """Open PDF Processing Studio in standalone mode (clear active preview & inputs)."""
        self.close_backstage()
        self._proc_preview_pane.clear()
        for edit in (
            self._comp_in,
            self._comp_out,
            self._p2i_in,
            self._pages_in,
            self._pages_out,
            self._split_in,
            self._rot_in,
            self._rot_out,
            self._reord_in,
            self._reord_out,
            self._flat_in,
            self._flat_out,
            self._wm_in,
            self._wm_out,
            self._num_in,
        ):
            edit.clear()
        self._active_proc_index = max(1, min(8, int(tool_idx)))
        if self._active_proc_index in self._proc_tool_buttons:
            self._proc_tool_buttons[self._active_proc_index].setChecked(True)
        self._tabs.setCurrentIndex(self._active_proc_index)

    def _on_proc_open_file_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self._t("dialog_open_pdf"), "", self._t("filter_pdf")
        )
        if not path:
            return
        pdf_path = Path(path)
        self._proc_preview_pane.load_pdf(pdf_path)
        self._on_proc_pdf_dropped(pdf_path)

    def _on_proc_new_blank_clicked(self) -> None:
        blank_path = self._viewer_tab.new_blank_document()
        self._proc_preview_pane.load_pdf(blank_path)
        self._on_proc_pdf_dropped(blank_path)

    def _select_processing_tool(self, tab_idx: int) -> None:
        self._active_proc_index = max(1, min(8, int(tab_idx)))
        if self._active_proc_index in self._proc_tool_buttons:
            self._proc_tool_buttons[self._active_proc_index].setChecked(True)
        self._tabs.setCurrentIndex(self._active_proc_index)
        self._prefill_active_tool_with_open_pdf(only_if_empty=True)

    def _prefill_active_tool_with_open_pdf(self, *, only_if_empty: bool = False) -> None:
        src = self._viewer_tab.document_path
        if src is None:
            return
        idx_map: dict[int, str] = {
            1: "compress",
            2: "convert",
            3: "pages",
            4: "split",
            5: "rotate",
            6: "reorder",
            7: "flatten",
            8: "watermark",
        }
        in_map: dict[int, QLineEdit] = {
            1: self._comp_in,
            2: self._p2i_in,
            3: self._pages_in,
            4: self._split_in,
            5: self._rot_in,
            6: self._reord_in,
            7: self._flat_in,
            8: self._wm_in,
        }
        key = idx_map.get(self._active_proc_index)
        in_edit = in_map.get(self._active_proc_index)
        if key is None or in_edit is None:
            return
        if only_if_empty and in_edit.text().strip():
            return
        self.send_pdf_to_tool(key, src)

    def _on_language_changed(self, _index: int) -> None:
        lang = self._lang_combo.currentData()
        if isinstance(lang, str):
            self.set_language(lang)

    def _update_window_title(self) -> None:
        base = self._t("app_title")
        if hasattr(self, "_viewer_tab") and self._viewer_tab.document_path is not None:
            doc_name = self._viewer_tab.document_path.name
            dirty = "*" if self._viewer_tab.session.is_dirty else ""
            self.setWindowTitle(f"{doc_name}{dirty} — {base}")
        else:
            self.setWindowTitle(base)

    def _sync_qat_and_title(self) -> None:
        self._update_window_title()
        if not hasattr(self, "_viewer_tab") or not hasattr(self, "_qat_save_btn"):
            return
        has_doc = self._viewer_tab.document_path is not None
        can_undo = self._viewer_tab.undo_stack.canUndo()
        can_redo = self._viewer_tab.undo_stack.canRedo()
        self._set_qat_state(
            self._qat_save_btn,
            has_doc,
            f"{self._t('viewer_save_copy')} (Ctrl+S)",
            "reason_no_document",
            "ext_tip_save",
        )
        self._set_qat_state(
            self._qat_print_btn,
            has_doc,
            f"{self._t('bs_print')} (Ctrl+P)",
            "reason_no_document",
            "ext_tip_print",
        )
        self._set_qat_state(
            self._qat_undo_btn,
            can_undo,
            f"{self._t('viewer_undo')} (Ctrl+Z)",
            "reason_nothing_to_undo",
            "ext_tip_undo",
        )
        self._set_qat_state(
            self._qat_redo_btn,
            can_redo,
            f"{self._t('viewer_redo')} (Ctrl+Y)",
            "reason_nothing_to_redo",
            "ext_tip_redo",
        )
        if hasattr(self, "_use_open_pdf_btn"):
            lbl_u = self._t("ribbon_use_open_pdf")
            base_tip = f"{lbl_u} — {self._t('proc_tip_use_open')}"
            self._set_qat_state(
                self._use_open_pdf_btn,
                has_doc,
                base_tip,
                "reason_no_document",
                "proc_tip_use_open",
            )

    def _set_qat_state(
        self,
        btn: QToolButton,
        enabled: bool,
        base_tip: str,
        reason_key: str,
        ext_key: str,
    ) -> None:
        btn.setEnabled(bool(enabled))
        if enabled:
            btn.setToolTip(base_tip)
        else:
            btn.setToolTip(
                f"{base_tip}\n({self._t('disabled_reason_prefix')}: {self._t(reason_key)})"
            )
        set_extended_tooltip(btn, self._t(ext_key))

    def _on_undo_redo_state_changed(self, can_undo: bool, can_redo: bool) -> None:
        if hasattr(self, "_qat_undo_btn"):
            self._set_qat_state(
                self._qat_undo_btn,
                can_undo,
                f"{self._t('viewer_undo')} (Ctrl+Z)",
                "reason_nothing_to_undo",
                "ext_tip_undo",
            )
            self._set_qat_state(
                self._qat_redo_btn,
                can_redo,
                f"{self._t('viewer_redo')} (Ctrl+Y)",
                "reason_nothing_to_redo",
                "ext_tip_redo",
            )

    def _retranslate_ui(self) -> None:
        self._update_window_title()

        for lbl, key in self._label_bindings:
            lbl.setText(self._t(key))
        for btn, key in self._button_bindings:
            btn.setText(self._t(key))
        for btn, key in self._button_tooltips:
            btn.setToolTip(self._t(key))
        for cb, key in self._checkbox_bindings:
            cb.setText(self._t(key))
        for grp, key in self._group_bindings:
            grp.setTitle(self._t(key))
        for edit, key in self._placeholder_bindings:
            edit.setPlaceholderText(self._t(key))

        for combo, items in self._combo_bindings:
            current_data = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for text_key, data_val in items:
                combo.addItem(self._t(text_key), data_val)
            restore_idx = combo.findData(current_data)
            combo.setCurrentIndex(restore_idx if restore_idx >= 0 else 0)
            combo.blockSignals(False)

        tab_keys = [
            "tab_viewer",
            "tab_compress",
            "tab_convert",
            "tab_pages",
            "tab_split_merge",
            "tab_rotate",
            "tab_reorder",
            "tab_flatten",
            "tab_watermark",
        ]
        for idx, key in enumerate(tab_keys):
            if idx < self._tabs.count():
                self._tabs.setTabText(idx, self._t(key))

        if hasattr(self, "_viewer_tab"):
            self._viewer_tab.retranslate_ui(self._lang)

        if hasattr(self, "_ribbon"):
            self._ribbon.setTabText(0, self._t("ribbon_home"))
            self._ribbon.setTabText(1, self._t("ribbon_comment"))
            self._ribbon.setTabText(2, self._t("ribbon_measure"))
            self._ribbon.setTabText(3, self._t("ribbon_view"))
        if hasattr(self, "_file_btn"):
            self._file_btn.setText(self._t("ribbon_file"))
            self._file_btn.setToolTip(self._t("ribbon_file"))
            set_extended_tooltip(self._file_btn, self._t("ext_tip_file"))
        if hasattr(self, "_theme_combo"):
            self._theme_combo.setToolTip(self._t("theme_label").rstrip(":"))
            set_extended_tooltip(self._theme_combo, self._t("ext_tip_theme"))
        if hasattr(self, "_shortcuts_btn"):
            self._shortcuts_btn.setToolTip(self._t("shortcuts_btn"))
            set_extended_tooltip(self._shortcuts_btn, self._t("ext_tip_shortcuts"))
        if hasattr(self, "_lang_combo"):
            self._lang_combo.setToolTip(self._t("language_label").rstrip(":"))
            set_extended_tooltip(self._lang_combo, self._t("ext_tip_lang"))
        if hasattr(self, "_qat_open_btn"):
            self._qat_open_btn.setToolTip(f"{self._t('viewer_open_pdf')} (Ctrl+O)")
            set_extended_tooltip(self._qat_open_btn, self._t("ext_tip_open"))
            self._sync_qat_and_title()
        if hasattr(self, "_proc_back_btn"):
            self._proc_back_btn.setText(self._t("proc_back_to_editor"))
            self._proc_back_btn.setToolTip(self._t("proc_tip_back"))
            set_extended_tooltip(self._proc_back_btn, self._t("proc_tip_back"))
            self._proc_open_btn.setText(self._t("proc_open_file_btn"))
            self._proc_open_btn.setToolTip(self._t("proc_tip_open"))
            set_extended_tooltip(self._proc_open_btn, self._t("proc_tip_open"))
            self._proc_new_btn.setText(self._t("proc_new_blank_btn"))
            self._proc_new_btn.setToolTip(self._t("proc_tip_new_blank"))
            set_extended_tooltip(self._proc_new_btn, self._t("proc_tip_new_blank"))
        if hasattr(self, "_backstage"):
            self._backstage.retranslate_ui(self._lang)
        if hasattr(self, "_comp_estimate_lbl"):
            self._update_compression_estimate()
        if hasattr(self, "_proc_tool_buttons"):
            proc_tip_keys = (
                "proc_tip_compress",
                "proc_tip_convert",
                "proc_tip_pages",
                "proc_tip_split_merge",
                "proc_tip_rotate",
                "proc_tip_reorder",
                "proc_tip_flatten",
                "proc_tip_watermark",
            )
            for idx, key in enumerate(tab_keys[1:], start=1):
                btn = self._proc_tool_buttons.get(idx)
                if btn is not None:
                    label = self._t(key)
                    btn.setText(label)
                    tip = self._t(proc_tip_keys[idx - 1])
                    btn.setToolTip(f"{label} — {tip}")
                    set_extended_tooltip(btn, tip)
        if hasattr(self, "_use_open_pdf_btn"):
            lbl_u = self._t("ribbon_use_open_pdf")
            self._use_open_pdf_btn.setText(lbl_u)
            self._sync_qat_and_title()
        if hasattr(self, "_proc_preview_pane"):
            self._proc_preview_pane.retranslate_ui(self._lang)

        if hasattr(self, "_toggle_report_btn"):
            self._update_report_toggle_text()

        if self._active_worker is not None:
            self._busy_label.setText(self._t("running"))
        else:
            self._busy_label.setText(self._t("ready"))

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setContentsMargins(6, 4, 6, 4)
        root_layout.setSpacing(4)

        # Compact utility controls mounted in the Ribbon's top-right corner
        corner = QWidget()
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 0, 2, 0)
        corner_layout.setSpacing(4)
        self._theme_combo = QComboBox()
        self._bind_combo(
            self._theme_combo,
            [
                ("theme_system", ThemeMode.SYSTEM.value),
                ("theme_light", ThemeMode.LIGHT.value),
                ("theme_dark", ThemeMode.DARK.value),
            ],
        )
        t_idx = self._theme_combo.findData(self._theme_mode.value)
        if t_idx >= 0:
            self._theme_combo.setCurrentIndex(t_idx)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        corner_layout.addWidget(self._theme_combo)

        self._shortcuts_btn = QToolButton()
        self._shortcuts_btn.setIconSize(QSize(16, 16))
        self._shortcuts_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._shortcuts_btn.setToolTip(self._t("shortcuts_btn"))
        self._shortcuts_btn.clicked.connect(self.show_shortcuts_dialog)
        corner_layout.addWidget(self._shortcuts_btn)

        self._lang_combo = QComboBox()
        self._lang_combo.addItem(tr("lang_pl", self._lang), "pl")
        self._lang_combo.addItem(tr("lang_en", self._lang), "en")
        init_idx = self._lang_combo.findData(self._lang)
        self._lang_combo.setCurrentIndex(init_idx if init_idx >= 0 else 0)
        self._bind_combo(self._lang_combo, [("lang_pl", "pl"), ("lang_en", "en")])
        self._lang_combo.currentIndexChanged.connect(self._on_language_changed)
        corner_layout.addWidget(self._lang_combo)

        # Tabs (tab bar hidden; driven cleanly by the 4-tab PDF-XChange Ribbon)
        self._tabs = QTabWidget()
        self._viewer_tab = PdfViewerTab(
            self._lang,
            on_result=self._display_result,
            on_error=self._on_task_failed,
            preferences=self._prefs,
            show_internal_ribbon=False,
        )
        self._viewer_tab.send_to_tool_requested.connect(self.send_pdf_to_tool)
        self._tabs.addTab(self._viewer_tab, "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_compress_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_convert_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_pages_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_split_merge_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_rotate_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_reorder_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_flatten_tab()), "")
        self._tabs.addTab(_wrap_in_scroll_area(self._build_watermark_tab()), "")
        self._tabs.tabBar().setVisible(False)

        # Unified Office / PDF-XChange Ribbon + Left File button + QAT
        self._viewer_tab.fullscreen_requested.connect(self.toggle_fullscreen)
        self._viewer_tab.shortcuts_requested.connect(self.show_shortcuts_dialog)

        self._file_btn = QPushButton()
        self._file_btn.setObjectName("fileTabButton")
        self._file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._file_btn.clicked.connect(lambda: self.open_backstage(0))

        left_corner = QWidget()
        left_corner.setObjectName("qatBar")
        left_c_l = QHBoxLayout(left_corner)
        left_c_l.setContentsMargins(2, 0, 6, 0)
        left_c_l.setSpacing(2)
        left_c_l.addWidget(self._file_btn)
        qat_sep = QFrame()
        qat_sep.setFrameShape(QFrame.Shape.VLine)
        qat_sep.setProperty("separator", True)
        left_c_l.addWidget(qat_sep)
        self._qat_open_btn = QToolButton()
        self._qat_open_btn.setIconSize(QSize(16, 16))
        self._qat_open_btn.setProperty("qatButton", True)
        self._qat_open_btn.clicked.connect(self._viewer_tab._on_open_clicked)
        self._qat_save_btn = QToolButton()
        self._qat_save_btn.setIconSize(QSize(16, 16))
        self._qat_save_btn.setProperty("qatButton", True)
        self._qat_save_btn.clicked.connect(self._viewer_tab._on_save_clicked)
        self._qat_print_btn = QToolButton()
        self._qat_print_btn.setIconSize(QSize(16, 16))
        self._qat_print_btn.setProperty("qatButton", True)
        self._qat_print_btn.clicked.connect(self.show_print_dialog)
        self._qat_undo_btn = QToolButton()
        self._qat_undo_btn.setIconSize(QSize(16, 16))
        self._qat_undo_btn.setProperty("qatButton", True)
        self._qat_undo_btn.setEnabled(False)
        self._qat_undo_btn.clicked.connect(lambda: self._viewer_tab.undo_stack.undo())
        self._qat_redo_btn = QToolButton()
        self._qat_redo_btn.setIconSize(QSize(16, 16))
        self._qat_redo_btn.setProperty("qatButton", True)
        self._qat_redo_btn.setEnabled(False)
        self._qat_redo_btn.clicked.connect(lambda: self._viewer_tab.undo_stack.redo())
        for qb in (
            self._qat_open_btn,
            self._qat_save_btn,
            self._qat_print_btn,
            self._qat_undo_btn,
            self._qat_redo_btn,
        ):
            left_c_l.addWidget(qb)
        self._viewer_tab.session_state_changed.connect(self._sync_qat_and_title)
        self._viewer_tab.undo_redo_state_changed.connect(self._on_undo_redo_state_changed)

        self._ribbon = QTabWidget()
        self._ribbon.setMaximumHeight(118)
        self._ribbon.setCornerWidget(left_corner, Qt.Corner.TopLeftCorner)
        self._ribbon.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self._ribbon.addTab(self._viewer_tab.ribbon_home_widget, "")
        self._ribbon.addTab(self._viewer_tab.ribbon_comment_widget, "")
        self._ribbon.addTab(self._viewer_tab.ribbon_measure_widget, "")
        self._ribbon.addTab(self._viewer_tab.ribbon_view_widget, "")
        self._ribbon.currentChanged.connect(self._on_ribbon_tab_changed)

        # Contextual Processing Studio header bar (hidden on Viewer, shown on Processing tabs)
        self._ribbon_processing = QWidget()
        self._ribbon_processing.setObjectName("processingHeaderBar")
        proc_bar = QHBoxLayout(self._ribbon_processing)
        proc_bar.setContentsMargins(6, 4, 6, 4)
        proc_bar.setSpacing(4)
        self._proc_back_btn = QToolButton()
        self._proc_back_btn.setIconSize(QSize(16, 16))
        self._proc_back_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._proc_back_btn.setProperty("tooltipDelayMs", PROCESSING_TOOLTIP_DELAY_MS)
        self._proc_back_btn.clicked.connect(lambda: self._tabs.setCurrentIndex(0))
        proc_bar.addWidget(self._proc_back_btn)

        self._proc_open_btn = QToolButton()
        self._proc_open_btn.setIconSize(QSize(16, 16))
        self._proc_open_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._proc_open_btn.setProperty("tooltipDelayMs", PROCESSING_TOOLTIP_DELAY_MS)
        self._proc_open_btn.clicked.connect(self._on_proc_open_file_clicked)
        proc_bar.addWidget(self._proc_open_btn)

        self._proc_new_btn = QToolButton()
        self._proc_new_btn.setIconSize(QSize(16, 16))
        self._proc_new_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._proc_new_btn.setProperty("tooltipDelayMs", PROCESSING_TOOLTIP_DELAY_MS)
        self._proc_new_btn.clicked.connect(self._on_proc_new_blank_clicked)
        proc_bar.addWidget(self._proc_new_btn)

        self._proc_group = QButtonGroup(self)
        self._proc_group.setExclusive(True)
        self._proc_tool_buttons: dict[int, QToolButton] = {}
        self._active_proc_index = 1
        for tab_idx in range(1, 9):
            pbtn = QToolButton()
            pbtn.setCheckable(True)
            pbtn.setIconSize(QSize(16, 16))
            pbtn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            pbtn.setProperty("tooltipDelayMs", PROCESSING_TOOLTIP_DELAY_MS)
            self._proc_group.addButton(pbtn, tab_idx)
            self._proc_tool_buttons[tab_idx] = pbtn
            proc_bar.addWidget(pbtn)
            pbtn.clicked.connect(
                lambda _checked=False, idx=tab_idx: self._select_processing_tool(idx)
            )
        self._proc_tool_buttons[1].setChecked(True)
        self._use_open_pdf_btn = QToolButton()
        self._use_open_pdf_btn.setIconSize(QSize(16, 16))
        self._use_open_pdf_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._use_open_pdf_btn.setProperty("tooltipDelayMs", PROCESSING_TOOLTIP_DELAY_MS)
        self._use_open_pdf_btn.clicked.connect(self._prefill_active_tool_with_open_pdf)
        proc_bar.addWidget(self._use_open_pdf_btn)
        proc_bar.addStretch(1)
        self._ribbon_processing.setVisible(False)

        # Shared single-window preview & page-selection pane for PDF Processing tools
        self._proc_preview_pane = PdfProcessingPreviewPane(self._lang)
        self._proc_preview_pane.setVisible(False)
        self._proc_preview_pane.pages_selection_changed.connect(self._on_proc_pages_selected)
        self._proc_preview_pane.pdf_dropped.connect(self._on_proc_pdf_dropped)

        self._body_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._body_splitter.addWidget(self._proc_preview_pane)
        self._body_splitter.addWidget(self._tabs)
        self._body_splitter.setStretchFactor(0, 1)
        self._body_splitter.setStretchFactor(1, 1)
        self._body_splitter.setSizes([560, 680])
        self._tabs.currentChanged.connect(self._on_main_tab_changed)

        self._wire_processing_input_previews()

        # Stacked main area: Page 0 = Workspace, Page 1 = 'File' Backstage
        self._workspace_page = QWidget()
        ws_l = QVBoxLayout(self._workspace_page)
        ws_l.setContentsMargins(0, 0, 0, 0)
        ws_l.setSpacing(2)
        ws_l.addWidget(self._ribbon)
        ws_l.addWidget(self._ribbon_processing)
        ws_l.addWidget(self._body_splitter, stretch=1)

        self._backstage = FileBackstageView(self._lang)
        self._backstage.close_backstage_requested.connect(self.close_backstage)
        self._backstage.open_file_requested.connect(self._on_backstage_open_file)
        self._backstage.open_recent_requested.connect(self._on_backstage_open_recent)
        self._backstage.save_copy_requested.connect(self._on_backstage_save_copy)
        self._backstage.save_as_requested.connect(self._on_backstage_save_copy)
        self._backstage.print_requested.connect(self.show_print_dialog)
        self._backstage.process_current_requested.connect(
            lambda: self.open_processing_for_current_doc(self._active_proc_index)
        )
        self._backstage.process_standalone_requested.connect(self.open_processing_standalone)
        self._backstage.new_blank_doc_requested.connect(self._on_backstage_new_blank)
        self._backstage.close_current_tab_requested.connect(self._on_backstage_close_current)
        self._backstage.close_all_tabs_requested.connect(self._on_backstage_close_all)
        self._backstage.theme_changed.connect(self.set_theme_mode)
        self._backstage.language_changed.connect(self.set_language)
        self._backstage.grid_mode_changed.connect(self._on_backstage_grid_changed)
        self._backstage.experimental_native_toggled.connect(
            self._viewer_tab.set_experimental_native_enabled
        )
        self._backstage.shortcuts_requested.connect(self.show_shortcuts_dialog)

        self._main_stack = QStackedWidget()
        self._main_stack.addWidget(self._workspace_page)
        self._main_stack.addWidget(self._backstage)
        root_layout.addWidget(self._main_stack, stretch=1)

        # Compact collapsible bottom status bar
        status_container = QWidget()
        status_layout = QVBoxLayout(status_container)
        status_layout.setContentsMargins(2, 2, 2, 0)
        status_layout.setSpacing(4)

        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(0, 0, 0, 0)
        bar_row.setSpacing(8)
        self._busy_label = QLabel()
        bar_row.addWidget(self._busy_label, stretch=1)
        self._progress_bar = QProgressBar()
        self._progress_bar.setFixedWidth(180)
        self._progress_bar.setFixedHeight(14)
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setRange(0, 1)
        self._progress_bar.setValue(0)
        bar_row.addWidget(self._progress_bar)
        self._open_folder_btn = self._make_button("open_output_folder")
        self._open_folder_btn.setEnabled(False)
        self._open_folder_btn.clicked.connect(self._open_output_folder)
        bar_row.addWidget(self._open_folder_btn)

        self._toggle_report_btn = QPushButton()
        self._toggle_report_btn.setCheckable(True)
        self._toggle_report_btn.setChecked(False)
        self._toggle_report_btn.toggled.connect(self.set_report_visible)
        bar_row.addWidget(self._toggle_report_btn)
        status_layout.addLayout(bar_row)

        self._report_view = QPlainTextEdit()
        self._report_view.setReadOnly(True)
        self._report_view.setFixedHeight(140)
        self._report_view.setVisible(False)
        status_layout.addWidget(self._report_view)

        status_container.setVisible(False)
        self._status_container = status_container
        root_layout.addWidget(status_container)

    def _path_row(
        self,
        line_edit: QLineEdit,
        button_key: str,
        callback: Callable[[], None],
    ) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(line_edit, stretch=1)
        btn = self._make_button(button_key)
        btn.clicked.connect(callback)
        layout.addWidget(btn)
        return row

    def _browse_open_pdf(self, target: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("dialog_open_pdf"),
            "",
            self._t("filter_pdf"),
        )
        if path:
            target.setText(path)

    def _browse_save_pdf(self, target: QLineEdit) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._t("dialog_save_pdf"),
            "",
            self._t("filter_pdf"),
        )
        if path:
            target.setText(path)

    def _browse_dir(self, target: QLineEdit) -> None:
        directory = QFileDialog.getExistingDirectory(self, self._t("dialog_select_dir"))
        if directory:
            target.setText(directory)

    def _browse_add_files(self, target: QListWidget, title_key: str, filter_key: str) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            self._t(title_key),
            "",
            self._t(filter_key),
        )
        for p in paths:
            target.addItem(p)

    # ------------------------------------------------------------------
    # Tab 1: Compress
    # ------------------------------------------------------------------

    def _build_compress_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        grp = self._make_group("compress_group")
        form = QFormLayout(grp)

        self._comp_in = DropLineEdit((".pdf",))
        self._comp_out = QLineEdit()
        form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._comp_in, "browse_file", lambda: self._browse_open_pdf(self._comp_in)
            ),
        )
        form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._comp_out, "browse_file", lambda: self._browse_save_pdf(self._comp_out)
            ),
        )

        self._comp_preset = QComboBox()
        self._bind_combo(
            self._comp_preset,
            [
                ("compress_preset_balanced", CompressionPreset.BALANCED),
                ("compress_preset_light", CompressionPreset.LIGHT),
                ("compress_preset_strong", CompressionPreset.STRONG),
                ("compress_preset_scan_grayscale", CompressionPreset.SCAN_GRAYSCALE),
            ],
        )
        self._comp_preset.currentIndexChanged.connect(self._on_comp_preset_changed)
        form.addRow(self._make_label("compress_preset"), self._comp_preset)

        # Intuitive Quality % slider (1..100%)
        qslider_row = QWidget()
        qslider_l = QHBoxLayout(qslider_row)
        qslider_l.setContentsMargins(0, 0, 0, 0)
        self._comp_quality_slider = QSlider(Qt.Orientation.Horizontal)
        self._comp_quality_slider.setRange(1, 100)
        self._comp_quality_slider.setValue(65)
        self._comp_quality_pct_lbl = QLabel("65%")
        self._comp_quality_pct_lbl.setMinimumWidth(40)
        self._comp_quality_slider.valueChanged.connect(self._on_comp_slider_changed)
        qslider_l.addWidget(self._comp_quality_slider, stretch=1)
        qslider_l.addWidget(self._comp_quality_pct_lbl)
        form.addRow(self._make_label("compress_quality_pct"), qslider_row)

        # Target maximum output size (auto binary-search quality)
        max_row = QWidget()
        max_l = QHBoxLayout(max_row)
        max_l.setContentsMargins(0, 0, 0, 0)
        self._comp_use_max_size = self._make_checkbox("compress_max_size_enable")
        self._comp_max_size_spin = QDoubleSpinBox()
        self._comp_max_size_spin.setRange(1.0, 2000.0)
        self._comp_max_size_spin.setDecimals(1)
        self._comp_max_size_spin.setValue(500.0)
        self._comp_max_size_spin.setEnabled(False)
        self._comp_max_size_unit = QComboBox()
        self._comp_max_size_unit.addItem("KB", 1024)
        self._comp_max_size_unit.addItem("MB", 1024 * 1024)
        self._comp_max_size_unit.setEnabled(False)
        self._comp_use_max_size.toggled.connect(self._comp_max_size_spin.setEnabled)
        self._comp_use_max_size.toggled.connect(self._comp_max_size_unit.setEnabled)
        self._comp_use_max_size.toggled.connect(lambda _c: self._schedule_comp_estimate())
        max_l.addWidget(self._comp_use_max_size)
        max_l.addWidget(self._comp_max_size_spin)
        max_l.addWidget(self._comp_max_size_unit)
        max_l.addStretch(1)
        form.addRow(self._make_label("compress_max_size_label"), max_row)

        # Live estimated compressed size card
        self._comp_estimate_lbl = QLabel()
        self._comp_estimate_lbl.setProperty("muted", True)
        self._comp_estimate_lbl.setWordWrap(True)
        form.addRow(self._make_label("compress_estimate_prefix"), self._comp_estimate_lbl)

        self._comp_in.textChanged.connect(lambda _t: self._schedule_comp_estimate())

        dpi_row = QWidget()
        dpi_layout = QHBoxLayout(dpi_row)
        dpi_layout.setContentsMargins(0, 0, 0, 0)
        self._comp_override_dpi = self._make_checkbox("compress_override_dpi")
        self._comp_dpi = QSpinBox()
        self._comp_dpi.setRange(36, 600)
        self._comp_dpi.setValue(150)
        self._comp_dpi.setEnabled(False)
        self._comp_override_dpi.toggled.connect(self._comp_dpi.setEnabled)
        dpi_layout.addWidget(self._comp_override_dpi)
        dpi_layout.addWidget(self._comp_dpi)
        dpi_layout.addStretch(1)
        form.addRow(self._make_label("dpi"), dpi_row)

        qual_row = QWidget()
        qual_layout = QHBoxLayout(qual_row)
        qual_layout.setContentsMargins(0, 0, 0, 0)
        self._comp_override_quality = self._make_checkbox("compress_override_quality")
        self._comp_quality = QSpinBox()
        self._comp_quality.setRange(10, 95)
        self._comp_quality.setValue(72)
        self._comp_quality.setEnabled(False)
        self._comp_override_quality.toggled.connect(self._comp_quality.setEnabled)
        qual_layout.addWidget(self._comp_override_quality)
        qual_layout.addWidget(self._comp_quality)
        qual_layout.addStretch(1)
        form.addRow(self._make_label("jpeg_quality"), qual_row)

        self._comp_grayscale = self._make_checkbox("compress_grayscale")
        self._comp_grayscale.toggled.connect(lambda _c: self._schedule_comp_estimate())
        self._comp_strip_meta = self._make_checkbox("compress_strip_metadata")
        self._comp_strip_meta.toggled.connect(lambda _c: self._schedule_comp_estimate())
        self._comp_overwrite = self._make_checkbox("allow_overwrite")
        form.addRow("", self._comp_grayscale)
        form.addRow("", self._comp_strip_meta)
        form.addRow("", self._comp_overwrite)

        self._comp_password = self._make_line_edit("password_placeholder")
        self._comp_password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(self._make_label("password"), self._comp_password)

        run_btn = self._make_button(
            "compress_run",
            tooltip_key="compress_tooltip",
            is_action=True,
        )
        run_btn.clicked.connect(self._run_compress)
        form.addRow("", run_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _run_compress(self) -> None:
        in_text = self._comp_in.text().strip()
        out_text = self._comp_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        preset = self._comp_preset.currentData()
        target_max_bytes: int | None = None
        if self._comp_use_max_size.isChecked():
            unit_mult = self._comp_max_size_unit.currentData()
            mult = int(unit_mult) if isinstance(unit_mult, (int, float)) else 1024
            target_max_bytes = max(1024, int(round(self._comp_max_size_spin.value() * mult)))

        config = CompressionConfig(
            preset=preset if isinstance(preset, CompressionPreset) else CompressionPreset.BALANCED,
            target_dpi=self._comp_dpi.value() if self._comp_override_dpi.isChecked() else None,
            jpeg_quality=(
                self._comp_quality.value() if self._comp_override_quality.isChecked() else None
            ),
            grayscale=True if self._comp_grayscale.isChecked() else None,
            strip_metadata=self._comp_strip_meta.isChecked(),
            allow_overwrite=self._comp_overwrite.isChecked(),
            password=self._comp_password.text() or None,
            quality_percent=(
                None
                if (self._comp_override_dpi.isChecked() or self._comp_override_quality.isChecked())
                else self._comp_quality_slider.value()
            ),
            target_max_bytes=target_max_bytes,
        )
        input_path = Path(in_text)
        output_path = Path(out_text)
        self._start_worker(lambda: compress_pdf(input_path, output_path, config))

    def _on_main_tab_changed(self, idx: int) -> None:
        is_proc = idx >= 1
        self._proc_preview_pane.setVisible(is_proc)
        self._ribbon_processing.setVisible(is_proc)
        if hasattr(self, "_ribbon"):
            self._ribbon.setMaximumHeight(34 if is_proc else 118)
        if hasattr(self, "_status_container"):
            self._status_container.setVisible(is_proc)

    def _on_backstage_open_file(self) -> None:
        self.close_backstage()
        self._viewer_tab._on_open_clicked()

    def _on_backstage_open_recent(self, path: Path) -> None:
        self.close_backstage()
        self._viewer_tab._open_recent_path(path)

    def _on_backstage_save_copy(self) -> None:
        self.close_backstage()
        self._viewer_tab._on_save_clicked()

    def _on_backstage_new_blank(self, width_pt: float, height_pt: float, pages: int) -> None:
        self.close_backstage()
        self._viewer_tab.new_blank_document(
            width_pt=width_pt, height_pt=height_pt, page_count=pages
        )
        self._tabs.setCurrentIndex(0)

    def _on_backstage_close_current(self) -> None:
        if self._viewer_tab.close_tab(self._viewer_tab._active_doc_idx, prompt=True):
            self.open_backstage(0)

    def _on_backstage_close_all(self) -> None:
        if self._viewer_tab.close_all_documents(prompt=True):
            self.open_backstage(0)

    def _on_backstage_grid_changed(self, mode_str: str) -> None:
        self._viewer_tab.set_grid_mode(
            GridSnapMode.GLOBAL if mode_str == "global" else GridSnapMode.OBJECT
        )

    def _on_comp_preset_changed(self, _idx: int) -> None:
        preset = self._comp_preset.currentData()
        preset_slider = {
            CompressionPreset.LIGHT: 82,
            CompressionPreset.BALANCED: 65,
            CompressionPreset.STRONG: 40,
            CompressionPreset.SCAN_GRAYSCALE: 55,
        }
        val = preset_slider.get(preset, 65) if isinstance(preset, CompressionPreset) else 65
        self._comp_quality_slider.blockSignals(True)
        self._comp_quality_slider.setValue(val)
        self._comp_quality_pct_lbl.setText(f"{val}%")
        self._comp_quality_slider.blockSignals(False)
        self._schedule_comp_estimate()

    def _on_comp_slider_changed(self, value: int) -> None:
        self._comp_quality_pct_lbl.setText(f"{value}%")
        self._schedule_comp_estimate()

    def _schedule_comp_estimate(self) -> None:
        if hasattr(self, "_comp_est_timer"):
            self._comp_est_timer.start()

    def _update_compression_estimate(self) -> None:
        if not hasattr(self, "_comp_estimate_lbl"):
            return
        raw = self._comp_in.text().strip()
        if not raw or not Path(raw).is_file():
            self._comp_estimate_lbl.setText(self._t("compress_estimate_no_file"))
            return
        if self._comp_use_max_size.isChecked():
            self._comp_estimate_lbl.setText(self._t("compress_target_hint"))
            return
        try:
            preset = self._comp_preset.currentData()
            cfg = CompressionConfig(
                preset=(
                    preset if isinstance(preset, CompressionPreset) else CompressionPreset.BALANCED
                ),
                target_dpi=self._comp_dpi.value() if self._comp_override_dpi.isChecked() else None,
                jpeg_quality=(
                    self._comp_quality.value() if self._comp_override_quality.isChecked() else None
                ),
                grayscale=True if self._comp_grayscale.isChecked() else None,
                strip_metadata=self._comp_strip_meta.isChecked(),
                password=self._comp_password.text() or None,
                quality_percent=(
                    None
                    if (
                        self._comp_override_dpi.isChecked()
                        or self._comp_override_quality.isChecked()
                    )
                    else self._comp_quality_slider.value()
                ),
            )
            est = estimate_compressed_size(Path(raw), cfg)
            orig_s = _format_bytes(est.original_bytes)
            est_s = _format_bytes(est.estimated_bytes)
            note = (
                f" — {self._t('compress_estimate_text_only')}"
                if est.text_only_pdf
                else f" ({est.effective_dpi} DPI, Q={est.effective_jpeg_quality})"
            )
            self._comp_estimate_lbl.setText(
                f"{orig_s} → ~{est_s} (-{est.estimated_reduction_percent:.1f}%){note}"
            )
        except Exception:
            self._comp_estimate_lbl.setText(self._t("compress_estimate_err"))

    # ------------------------------------------------------------------
    # Tab 2: Convert (PDF <-> Images)
    # ------------------------------------------------------------------

    def _build_convert_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        # PDF -> Images
        p2i_grp = self._make_group("convert_pdf_to_img_group")
        p2i_form = QFormLayout(p2i_grp)

        self._p2i_in = DropLineEdit((".pdf",))
        self._p2i_out_dir = QLineEdit()
        p2i_form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._p2i_in, "browse_file", lambda: self._browse_open_pdf(self._p2i_in)
            ),
        )
        p2i_form.addRow(
            self._make_label("output_dir"),
            self._path_row(
                self._p2i_out_dir, "browse_dir", lambda: self._browse_dir(self._p2i_out_dir)
            ),
        )

        self._p2i_format = QComboBox()
        self._bind_combo(
            self._p2i_format,
            [
                ("PNG", OutputImageFormat.PNG),
                ("JPG", OutputImageFormat.JPG),
                ("TIFF", OutputImageFormat.TIFF),
                ("WebP", OutputImageFormat.WEBP),
            ],
        )
        # Note: format names are language-neutral; keep plain text overrides in combo helper
        p2i_form.addRow(self._make_label("convert_img_format"), self._p2i_format)

        self._p2i_dpi = QSpinBox()
        self._p2i_dpi.setRange(36, 600)
        self._p2i_dpi.setValue(150)
        p2i_form.addRow(self._make_label("dpi"), self._p2i_dpi)

        self._p2i_pages = self._make_line_edit("page_range_placeholder")
        p2i_form.addRow(self._make_label("page_range"), self._p2i_pages)

        self._p2i_prefix = self._make_line_edit("convert_prefix_placeholder")
        p2i_form.addRow(self._make_label("convert_prefix"), self._p2i_prefix)

        self._p2i_overwrite = self._make_checkbox("allow_overwrite")
        p2i_form.addRow("", self._p2i_overwrite)

        p2i_btn = self._make_button(
            "convert_pdf_to_img_run",
            tooltip_key="convert_pdf_to_img_tooltip",
            is_action=True,
        )
        p2i_btn.clicked.connect(self._run_pdf_to_images)
        p2i_form.addRow("", p2i_btn)
        layout.addWidget(p2i_grp)

        # Images -> PDF
        i2p_grp = self._make_group("convert_img_to_pdf_group")
        i2p_form = QFormLayout(i2p_grp)

        self._i2p_list = DropFileListWidget(
            (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")
        )
        self._i2p_list.setMaximumHeight(110)
        i2p_btns = QHBoxLayout()
        add_img_btn = self._make_button("browse_files")
        add_img_btn.clicked.connect(
            lambda: self._browse_add_files(self._i2p_list, "dialog_open_images", "filter_images")
        )
        clear_img_btn = self._make_button("clear_list")
        clear_img_btn.clicked.connect(self._i2p_list.clear)
        i2p_btns.addWidget(add_img_btn)
        i2p_btns.addWidget(clear_img_btn)
        i2p_btns.addStretch(1)

        img_box = QWidget()
        img_box_layout = QVBoxLayout(img_box)
        img_box_layout.setContentsMargins(0, 0, 0, 0)
        img_box_layout.addWidget(self._i2p_list)
        img_box_layout.addLayout(i2p_btns)
        i2p_form.addRow(self._make_label("convert_input_images"), img_box)

        self._i2p_out = QLineEdit()
        i2p_form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._i2p_out, "browse_file", lambda: self._browse_save_pdf(self._i2p_out)
            ),
        )

        self._i2p_page_size = QComboBox()
        self._bind_combo(
            self._i2p_page_size,
            [
                ("convert_page_size_auto", "auto"),
                ("A4", "A4"),
                ("A3", "A3"),
                ("Letter", "Letter"),
            ],
        )
        i2p_form.addRow(self._make_label("convert_page_size"), self._i2p_page_size)

        self._i2p_dpi = QSpinBox()
        self._i2p_dpi.setRange(36, 600)
        self._i2p_dpi.setValue(150)
        i2p_form.addRow(self._make_label("dpi"), self._i2p_dpi)

        self._i2p_overwrite = self._make_checkbox("allow_overwrite")
        i2p_form.addRow("", self._i2p_overwrite)

        i2p_btn = self._make_button(
            "convert_img_to_pdf_run",
            tooltip_key="convert_img_to_pdf_tooltip",
            is_action=True,
        )
        i2p_btn.clicked.connect(self._run_images_to_pdf)
        i2p_form.addRow("", i2p_btn)
        layout.addWidget(i2p_grp)

        layout.addStretch(1)
        return page

    def _run_pdf_to_images(self) -> None:
        in_text = self._p2i_in.text().strip()
        out_dir = self._p2i_out_dir.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_dir:
            return self._show_validation_error("err_missing_output_dir")

        fmt = self._p2i_format.currentData()
        config = PdfToImagesConfig(
            output_format=fmt if isinstance(fmt, OutputImageFormat) else OutputImageFormat.PNG,
            dpi=self._p2i_dpi.value(),
            pages=self._p2i_pages.text().strip() or None,
            prefix=self._p2i_prefix.text().strip() or None,
            allow_overwrite=self._p2i_overwrite.isChecked(),
        )
        input_path = Path(in_text)
        output_path = Path(out_dir)
        self._start_worker(lambda: pdf_to_images(input_path, output_path, config))

    def _run_images_to_pdf(self) -> None:
        images = [Path(self._i2p_list.item(i).text()) for i in range(self._i2p_list.count())]
        out_text = self._i2p_out.text().strip()
        if not images:
            return self._show_validation_error("err_missing_images")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        page_size = self._i2p_page_size.currentData()
        config = ImagesToPdfConfig(
            page_size=str(page_size) if page_size else "auto",
            dpi=self._i2p_dpi.value(),
            allow_overwrite=self._i2p_overwrite.isChecked(),
        )
        output_path = Path(out_text)
        self._start_worker(lambda: images_to_pdf(images, output_path, config))

    # ------------------------------------------------------------------
    # Tab 3: Pages (Extract / Delete / Remove Blank)
    # ------------------------------------------------------------------

    def _build_pages_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        grp = self._make_group("pages_group")
        form = QFormLayout(grp)

        self._pages_in = DropLineEdit((".pdf",))
        self._pages_out = QLineEdit()
        form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._pages_in, "browse_file", lambda: self._browse_open_pdf(self._pages_in)
            ),
        )
        form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._pages_out, "browse_file", lambda: self._browse_save_pdf(self._pages_out)
            ),
        )

        self._pages_action = QComboBox()
        self._bind_combo(
            self._pages_action,
            [
                ("pages_action_extract", "extract"),
                ("pages_action_delete", "delete"),
                ("pages_action_remove_blank", "remove_blank"),
            ],
        )
        self._pages_action.currentIndexChanged.connect(self._update_pages_mode_ui)
        form.addRow(self._make_label("pages_action"), self._pages_action)

        self._pages_spec = self._make_line_edit("page_range_required_placeholder")
        form.addRow(self._make_label("pages_spec"), self._pages_spec)

        self._blank_grp = self._make_group("pages_blank_group")
        blank_form = QFormLayout(self._blank_grp)
        self._blank_white = QSpinBox()
        self._blank_white.setRange(100, 254)
        self._blank_white.setValue(240)
        self._blank_ink = QDoubleSpinBox()
        self._blank_ink.setRange(0.0, 0.5)
        self._blank_ink.setSingleStep(0.001)
        self._blank_ink.setDecimals(4)
        self._blank_ink.setValue(0.005)
        self._blank_margin = QDoubleSpinBox()
        self._blank_margin.setRange(0.0, 0.24)
        self._blank_margin.setSingleStep(0.01)
        self._blank_margin.setDecimals(3)
        self._blank_margin.setValue(0.04)
        self._blank_dpi = QSpinBox()
        self._blank_dpi.setRange(36, 300)
        self._blank_dpi.setValue(72)
        blank_form.addRow(self._make_label("pages_white_threshold"), self._blank_white)
        blank_form.addRow(self._make_label("pages_max_ink_ratio"), self._blank_ink)
        blank_form.addRow(self._make_label("pages_margin_ratio"), self._blank_margin)
        blank_form.addRow(self._make_label("pages_render_dpi"), self._blank_dpi)
        self._blank_grp.setEnabled(False)
        form.addRow(self._blank_grp)

        self._pages_overwrite = self._make_checkbox("allow_overwrite")
        form.addRow("", self._pages_overwrite)

        run_btn = self._make_button(
            "pages_run",
            tooltip_key="pages_tooltip",
            is_action=True,
        )
        run_btn.clicked.connect(self._run_pages)
        form.addRow("", run_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _update_pages_mode_ui(self) -> None:
        action = self._pages_action.currentData()
        is_blank = action == "remove_blank"
        self._pages_spec.setEnabled(not is_blank)
        self._blank_grp.setEnabled(is_blank)

    def _run_pages(self) -> None:
        in_text = self._pages_in.text().strip()
        out_text = self._pages_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        input_path = Path(in_text)
        output_path = Path(out_text)
        action = self._pages_action.currentData()
        overwrite = self._pages_overwrite.isChecked()

        if action == "remove_blank":
            cfg = BlankDetectionConfig(
                white_threshold=self._blank_white.value(),
                max_ink_ratio=self._blank_ink.value(),
                margin_ratio=self._blank_margin.value(),
                render_dpi=self._blank_dpi.value(),
            )
            self._start_worker(
                lambda: remove_blank_pages(input_path, output_path, cfg, allow_overwrite=overwrite)
            )
            return

        spec = self._pages_spec.text().strip()
        if not spec:
            return self._show_validation_error("err_missing_page_spec")

        if action == "delete":
            self._start_worker(
                lambda: delete_pages(input_path, output_path, spec, allow_overwrite=overwrite)
            )
        else:
            self._start_worker(
                lambda: extract_pages(input_path, output_path, spec, allow_overwrite=overwrite)
            )

    # ------------------------------------------------------------------
    # Tab 4: Split & Merge
    # ------------------------------------------------------------------

    def _build_split_merge_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        # Split
        split_grp = self._make_group("split_group")
        s_form = QFormLayout(split_grp)
        self._split_in = DropLineEdit((".pdf",))
        self._split_out_dir = QLineEdit()
        s_form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._split_in, "browse_file", lambda: self._browse_open_pdf(self._split_in)
            ),
        )
        s_form.addRow(
            self._make_label("output_dir"),
            self._path_row(
                self._split_out_dir, "browse_dir", lambda: self._browse_dir(self._split_out_dir)
            ),
        )

        self._split_mode = QComboBox()
        self._bind_combo(
            self._split_mode,
            [
                ("split_mode_single_pages", SplitMode.SINGLE_PAGES),
                ("split_mode_every_n", SplitMode.EVERY_N),
                ("split_mode_ranges", SplitMode.RANGES),
            ],
        )
        self._split_mode.currentIndexChanged.connect(self._update_split_mode_ui)
        s_form.addRow(self._make_label("split_mode"), self._split_mode)

        self._split_chunk = QSpinBox()
        self._split_chunk.setRange(1, 10000)
        self._split_chunk.setValue(2)
        self._split_chunk.setEnabled(False)
        s_form.addRow(self._make_label("split_chunk_size"), self._split_chunk)

        self._split_ranges = self._make_line_edit("split_ranges_placeholder")
        self._split_ranges.setEnabled(False)
        s_form.addRow(self._make_label("split_ranges"), self._split_ranges)

        self._split_overwrite = self._make_checkbox("allow_overwrite")
        s_form.addRow("", self._split_overwrite)

        split_btn = self._make_button("split_run", tooltip_key="split_tooltip", is_action=True)
        split_btn.clicked.connect(self._run_split)
        s_form.addRow("", split_btn)
        layout.addWidget(split_grp)

        # Merge
        merge_grp = self._make_group("merge_group")
        m_form = QFormLayout(merge_grp)

        self._merge_list = DropFileListWidget((".pdf",))
        self._merge_list.setMaximumHeight(120)
        m_btns = QHBoxLayout()
        add_pdf_btn = self._make_button("browse_files")
        add_pdf_btn.clicked.connect(
            lambda: self._browse_add_files(self._merge_list, "dialog_open_pdfs", "filter_pdf")
        )
        clear_pdf_btn = self._make_button("clear_list")
        clear_pdf_btn.clicked.connect(self._merge_list.clear)
        m_btns.addWidget(add_pdf_btn)
        m_btns.addWidget(clear_pdf_btn)
        m_btns.addStretch(1)

        merge_box = QWidget()
        merge_box_layout = QVBoxLayout(merge_box)
        merge_box_layout.setContentsMargins(0, 0, 0, 0)
        merge_box_layout.addWidget(self._merge_list)
        merge_box_layout.addLayout(m_btns)
        m_form.addRow(self._make_label("merge_input_pdfs"), merge_box)

        self._merge_out = QLineEdit()
        m_form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._merge_out, "browse_file", lambda: self._browse_save_pdf(self._merge_out)
            ),
        )

        self._merge_overwrite = self._make_checkbox("allow_overwrite")
        m_form.addRow("", self._merge_overwrite)

        merge_btn = self._make_button("merge_run", tooltip_key="merge_tooltip", is_action=True)
        merge_btn.clicked.connect(self._run_merge)
        m_form.addRow("", merge_btn)
        layout.addWidget(merge_grp)

        layout.addStretch(1)
        return page

    def _update_split_mode_ui(self) -> None:
        mode = self._split_mode.currentData()
        self._split_chunk.setEnabled(mode == SplitMode.EVERY_N)
        self._split_ranges.setEnabled(mode == SplitMode.RANGES)

    def _run_split(self) -> None:
        in_text = self._split_in.text().strip()
        out_dir = self._split_out_dir.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_dir:
            return self._show_validation_error("err_missing_output_dir")

        mode = self._split_mode.currentData()
        split_mode = mode if isinstance(mode, SplitMode) else SplitMode.SINGLE_PAGES
        ranges: tuple[str, ...] = ()
        if split_mode is SplitMode.RANGES:
            raw_ranges = [
                part.strip() for part in self._split_ranges.text().split(";") if part.strip()
            ]
            if not raw_ranges:
                return self._show_validation_error("err_invalid_ranges")
            ranges = tuple(raw_ranges)

        config = SplitConfig(
            mode=split_mode,
            chunk_size=self._split_chunk.value() if split_mode is SplitMode.EVERY_N else None,
            ranges=ranges,
            allow_overwrite=self._split_overwrite.isChecked(),
        )
        input_path = Path(in_text)
        output_path = Path(out_dir)
        self._start_worker(lambda: split_pdf(input_path, output_path, config))

    def _run_merge(self) -> None:
        pdfs = [Path(self._merge_list.item(i).text()) for i in range(self._merge_list.count())]
        out_text = self._merge_out.text().strip()
        if len(pdfs) < 2:
            return self._show_validation_error("err_min_merge_pdfs")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        output_path = Path(out_text)
        overwrite = self._merge_overwrite.isChecked()
        self._start_worker(lambda: merge_pdfs(pdfs, output_path, allow_overwrite=overwrite))

    # ------------------------------------------------------------------
    # Tab 5: Rotate
    # ------------------------------------------------------------------

    def _build_rotate_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        grp = self._make_group("rotate_group")
        form = QFormLayout(grp)

        self._rot_in = DropLineEdit((".pdf",))
        self._rot_out = QLineEdit()
        form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._rot_in, "browse_file", lambda: self._browse_open_pdf(self._rot_in)
            ),
        )
        form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._rot_out, "browse_file", lambda: self._browse_save_pdf(self._rot_out)
            ),
        )

        self._rot_angle = QComboBox()
        self._rot_angle.addItem("90°", 90)
        self._rot_angle.addItem("180°", 180)
        self._rot_angle.addItem("270°", 270)
        form.addRow(self._make_label("rotate_angle"), self._rot_angle)

        self._rot_pages = self._make_line_edit("page_range_placeholder")
        form.addRow(self._make_label("page_range"), self._rot_pages)

        self._rot_overwrite = self._make_checkbox("allow_overwrite")
        form.addRow("", self._rot_overwrite)

        run_btn = self._make_button("rotate_run", tooltip_key="rotate_tooltip", is_action=True)
        run_btn.clicked.connect(self._run_rotate)
        form.addRow("", run_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _run_rotate(self) -> None:
        in_text = self._rot_in.text().strip()
        out_text = self._rot_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        angle = int(self._rot_angle.currentData())
        pages = self._rot_pages.text().strip() or None
        overwrite = self._rot_overwrite.isChecked()
        input_path = Path(in_text)
        output_path = Path(out_text)
        self._start_worker(
            lambda: rotate_pages(
                input_path,
                output_path,
                angle,
                pages=pages,
                allow_overwrite=overwrite,
            )
        )

    # ------------------------------------------------------------------
    # Tab 6: Reorder
    # ------------------------------------------------------------------

    def _build_reorder_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        grp = self._make_group("reorder_group")
        form = QFormLayout(grp)

        self._reord_in = DropLineEdit((".pdf",))
        self._reord_out = QLineEdit()
        form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._reord_in, "browse_file", lambda: self._browse_open_pdf(self._reord_in)
            ),
        )
        form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._reord_out, "browse_file", lambda: self._browse_save_pdf(self._reord_out)
            ),
        )

        self._reord_order = self._make_line_edit("reorder_order_placeholder")
        form.addRow(self._make_label("reorder_order"), self._reord_order)

        self._reord_overwrite = self._make_checkbox("allow_overwrite")
        form.addRow("", self._reord_overwrite)

        run_btn = self._make_button("reorder_run", tooltip_key="reorder_tooltip", is_action=True)
        run_btn.clicked.connect(self._run_reorder)
        form.addRow("", run_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _run_reorder(self) -> None:
        in_text = self._reord_in.text().strip()
        out_text = self._reord_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        raw = self._reord_order.text().strip()
        try:
            order = [int(tok.strip()) for tok in raw.split(",") if tok.strip()]
        except ValueError:
            return self._show_validation_error("err_invalid_order")
        if not order or any(n < 1 for n in order):
            return self._show_validation_error("err_invalid_order")

        input_path = Path(in_text)
        output_path = Path(out_text)
        overwrite = self._reord_overwrite.isChecked()
        self._start_worker(
            lambda: reorder_pages(input_path, output_path, order, allow_overwrite=overwrite)
        )

    # ------------------------------------------------------------------
    # Tab 7: Flatten
    # ------------------------------------------------------------------

    def _build_flatten_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        grp = self._make_group("flatten_group")
        form = QFormLayout(grp)

        self._flat_in = DropLineEdit((".pdf",))
        self._flat_out = QLineEdit()
        form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._flat_in, "browse_file", lambda: self._browse_open_pdf(self._flat_in)
            ),
        )
        form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._flat_out, "browse_file", lambda: self._browse_save_pdf(self._flat_out)
            ),
        )

        self._flat_mode = QComboBox()
        self._bind_combo(
            self._flat_mode,
            [
                ("flatten_mode_vector", FlattenMode.VECTOR),
                ("flatten_mode_raster", FlattenMode.RASTER),
            ],
        )
        self._flat_mode.currentIndexChanged.connect(self._update_flatten_mode_ui)
        form.addRow(self._make_label("flatten_mode"), self._flat_mode)

        self._flat_annots = self._make_checkbox("flatten_annots", checked=True)
        self._flat_widgets = self._make_checkbox("flatten_widgets", checked=True)
        form.addRow("", self._flat_annots)
        form.addRow("", self._flat_widgets)

        self._flat_dpi = QSpinBox()
        self._flat_dpi.setRange(72, 600)
        self._flat_dpi.setValue(200)
        self._flat_dpi.setEnabled(False)
        form.addRow(self._make_label("flatten_raster_dpi"), self._flat_dpi)

        self._flat_overwrite = self._make_checkbox("allow_overwrite")
        form.addRow("", self._flat_overwrite)

        run_btn = self._make_button("flatten_run", tooltip_key="flatten_tooltip", is_action=True)
        run_btn.clicked.connect(self._run_flatten)
        form.addRow("", run_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _update_flatten_mode_ui(self) -> None:
        mode = self._flat_mode.currentData()
        self._flat_dpi.setEnabled(mode == FlattenMode.RASTER)

    def _run_flatten(self) -> None:
        in_text = self._flat_in.text().strip()
        out_text = self._flat_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")

        mode = self._flat_mode.currentData()
        config = FlattenConfig(
            mode=mode if isinstance(mode, FlattenMode) else FlattenMode.VECTOR,
            flatten_annotations=self._flat_annots.isChecked(),
            flatten_widgets=self._flat_widgets.isChecked(),
            raster_dpi=self._flat_dpi.value(),
            allow_overwrite=self._flat_overwrite.isChecked(),
        )
        input_path = Path(in_text)
        output_path = Path(out_text)
        self._start_worker(lambda: flatten_pdf(input_path, output_path, config))

    # ------------------------------------------------------------------
    # Tab 8: Watermark & Page Numbering
    # ------------------------------------------------------------------

    def _build_watermark_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        # Watermark group
        wm_grp = self._make_group("watermark_group")
        wm_form = QFormLayout(wm_grp)
        self._wm_in = DropLineEdit((".pdf",))
        self._wm_out = QLineEdit()
        wm_form.addRow(
            self._make_label("input_pdf"),
            self._path_row(self._wm_in, "browse_file", lambda: self._browse_open_pdf(self._wm_in)),
        )
        wm_form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._wm_out, "browse_file", lambda: self._browse_save_pdf(self._wm_out)
            ),
        )
        self._wm_text = self._make_line_edit("watermark_text_placeholder")
        wm_form.addRow(self._make_label("watermark_text"), self._wm_text)

        self._wm_image = QLineEdit()
        wm_form.addRow(
            self._make_label("watermark_image"),
            self._path_row(
                self._wm_image,
                "browse_file",
                lambda: self._browse_open_image(self._wm_image),
            ),
        )
        self._wm_opacity = QSpinBox()
        self._wm_opacity.setRange(5, 100)
        self._wm_opacity.setValue(25)
        wm_form.addRow(self._make_label("watermark_opacity"), self._wm_opacity)

        self._wm_rotation = QDoubleSpinBox()
        self._wm_rotation.setRange(-180.0, 180.0)
        self._wm_rotation.setValue(45.0)
        wm_form.addRow(self._make_label("watermark_rotation"), self._wm_rotation)

        self._wm_font_size = QDoubleSpinBox()
        self._wm_font_size.setRange(8.0, 200.0)
        self._wm_font_size.setValue(48.0)
        wm_form.addRow(self._make_label("watermark_font_size"), self._wm_font_size)

        self._wm_pages = self._make_line_edit("page_range_placeholder")
        wm_form.addRow(self._make_label("page_range"), self._wm_pages)
        self._wm_tiled = self._make_checkbox("watermark_tiled")
        self._wm_overwrite = self._make_checkbox("allow_overwrite")
        wm_form.addRow("", self._wm_tiled)
        wm_form.addRow("", self._wm_overwrite)

        wm_btn = self._make_button(
            "watermark_run", tooltip_key="watermark_tooltip", is_action=True
        )
        wm_btn.clicked.connect(self._run_watermark)
        wm_form.addRow("", wm_btn)
        layout.addWidget(wm_grp)

        # Page Numbering group
        num_grp = self._make_group("numbers_group")
        num_form = QFormLayout(num_grp)
        self._num_in = DropLineEdit((".pdf",))
        self._num_out = QLineEdit()
        num_form.addRow(
            self._make_label("input_pdf"),
            self._path_row(
                self._num_in, "browse_file", lambda: self._browse_open_pdf(self._num_in)
            ),
        )
        num_form.addRow(
            self._make_label("output_pdf"),
            self._path_row(
                self._num_out, "browse_file", lambda: self._browse_save_pdf(self._num_out)
            ),
        )
        self._num_template = QLineEdit("Strona {n} / {total}")
        num_form.addRow(self._make_label("numbers_template"), self._num_template)

        self._num_pos = QComboBox()
        self._bind_combo(
            self._num_pos,
            [
                ("numbers_pos_bottom_center", PageNumberPosition.BOTTOM_CENTER),
                ("numbers_pos_bottom_right", PageNumberPosition.BOTTOM_RIGHT),
                ("numbers_pos_bottom_left", PageNumberPosition.BOTTOM_LEFT),
                ("numbers_pos_top_center", PageNumberPosition.TOP_CENTER),
                ("numbers_pos_top_right", PageNumberPosition.TOP_RIGHT),
                ("numbers_pos_top_left", PageNumberPosition.TOP_LEFT),
            ],
        )
        num_form.addRow(self._make_label("numbers_position"), self._num_pos)

        self._num_start = QSpinBox()
        self._num_start.setRange(0, 100_000)
        self._num_start.setValue(1)
        num_form.addRow(self._make_label("numbers_start"), self._num_start)

        self._num_pages = self._make_line_edit("page_range_placeholder")
        num_form.addRow(self._make_label("page_range"), self._num_pages)
        self._num_overwrite = self._make_checkbox("allow_overwrite")
        num_form.addRow("", self._num_overwrite)

        num_btn = self._make_button(
            "numbers_run", tooltip_key="numbers_tooltip", is_action=True
        )
        num_btn.clicked.connect(self._run_page_numbers)
        num_form.addRow("", num_btn)
        layout.addWidget(num_grp)

        layout.addStretch(1)
        return page

    def _browse_open_image(self, target: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self._t("dialog_open_images"), "", self._t("filter_images")
        )
        if path:
            target.setText(path)

    def _run_watermark(self) -> None:
        in_text = self._wm_in.text().strip()
        out_text = self._wm_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")
        wm_text = self._wm_text.text().strip() or None
        wm_img = self._wm_image.text().strip() or None
        if bool(wm_text) == bool(wm_img):
            return self._show_validation_error("err_missing_watermark")
        cfg = WatermarkConfig(
            text=wm_text,
            image_path=Path(wm_img) if wm_img else None,
            opacity=self._wm_opacity.value() / 100.0,
            rotation=self._wm_rotation.value(),
            font_size=self._wm_font_size.value(),
            tiled=self._wm_tiled.isChecked(),
            pages=self._wm_pages.text().strip() or None,
            allow_overwrite=self._wm_overwrite.isChecked(),
        )
        self._start_worker(lambda: apply_watermark(Path(in_text), Path(out_text), cfg))

    def _run_page_numbers(self) -> None:
        in_text = self._num_in.text().strip()
        out_text = self._num_out.text().strip()
        if not in_text:
            return self._show_validation_error("err_missing_input_pdf")
        if not out_text:
            return self._show_validation_error("err_missing_output_pdf")
        pos = self._num_pos.currentData()
        pos_val = (
            pos
            if isinstance(pos, PageNumberPosition)
            else PageNumberPosition(pos)
            if isinstance(pos, str)
            else PageNumberPosition.BOTTOM_CENTER
        )
        cfg = PageNumberConfig(
            template=self._num_template.text().strip() or "Page {n} / {total}",
            position=pos_val,
            start_number=self._num_start.value(),
            pages=self._num_pages.text().strip() or None,
            allow_overwrite=self._num_overwrite.isChecked(),
        )
        self._start_worker(lambda: apply_page_numbers(Path(in_text), Path(out_text), cfg))

    # ------------------------------------------------------------------
    # Worker execution & reporting
    # ------------------------------------------------------------------

    def _set_busy(self, busy: bool) -> None:
        for btn in self._action_buttons:
            btn.setEnabled(not busy)
        if busy:
            self._busy_label.setText(self._t("running"))
            self._progress_bar.setRange(0, 0)
        else:
            self._busy_label.setText(self._t("ready"))
            self._progress_bar.setRange(0, 1)
            self._progress_bar.setValue(0)

    def _set_status_ready(self) -> None:
        self._report_view.setPlainText(self._t("ready"))

    def _show_validation_error(self, key: str) -> None:
        self._report_view.setPlainText(f"[{self._t('validation_error')}] {self._t(key)}")

    def _start_worker(self, task: Callable[[], OperationResult]) -> None:
        if self._active_worker is not None:
            return
        worker = CoreTaskWorker(task)
        self._active_worker = worker
        worker.signals.finished.connect(self._on_task_finished, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(self._on_task_failed, Qt.ConnectionType.QueuedConnection)
        self._set_busy(True)
        self._thread_pool.start(worker)

    def _on_task_finished(self, result: object) -> None:
        self._active_worker = None
        self._set_busy(False)
        if isinstance(result, OperationResult):
            self._display_result(result)
        else:
            self._report_view.setPlainText(str(result))

    def _on_task_failed(self, error_message: str) -> None:
        self._active_worker = None
        self._set_busy(False)
        self._report_view.setPlainText(
            f"[{self._t('error_title')}] {self._t('report_failed').format(error=error_message)}"
        )

    def _display_result(self, result: OperationResult) -> None:
        lines = [
            f"{self._t('report_operation')}: {result.operation}",
            f"{self._t('report_status')}: {result.status.value.upper()}",
        ]

        if result.output_paths:
            lines.append(f"{self._t('report_outputs')}:")
            for p in result.output_paths:
                lines.append(f"  - {p}")
            first_out = result.output_paths[0]
            self._last_output_dir = first_out if first_out.is_dir() else first_out.parent
            self._open_folder_btn.setEnabled(True)

        if result.warnings:
            lines.append(f"{self._t('report_warnings')}:")
            for w in result.warnings:
                lines.append(f"  ! {w}")

        metrics = result.metrics
        if "size_before_bytes" in metrics and "size_after_bytes" in metrics:
            before = int(metrics["size_before_bytes"])
            after = int(metrics["size_after_bytes"])
            saved = int(metrics.get("saved_bytes", before - after))
            pct = metrics.get("reduction_percent", 0.0)
            lines.append(
                self._t("report_compression_summary").format(
                    before=_format_bytes(before),
                    after=_format_bytes(after),
                    saved=_format_bytes(saved),
                    pct=pct,
                )
            )

        if metrics:
            lines.append(f"{self._t('report_metrics')}:")
            for key, value in metrics.items():
                lines.append(f"  {key}: {value}")

        self._report_view.setPlainText("\n".join(lines))

    def _open_output_folder(self) -> None:
        if self._last_output_dir is None or not self._last_output_dir.exists():
            self._report_view.appendPlainText(self._t("no_output_folder"))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_output_dir)))

    def set_report_visible(self, visible: bool) -> None:
        """Expand or collapse the bottom output report panel."""
        self._report_view.setVisible(visible)
        self._toggle_report_btn.blockSignals(True)
        self._toggle_report_btn.setChecked(visible)
        self._toggle_report_btn.blockSignals(False)
        self._update_report_toggle_text()

    def _update_report_toggle_text(self) -> None:
        key = "report_hide" if not self._report_view.isHidden() else "report_show"
        self._toggle_report_btn.setText(self._t(key))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        """Accept drag operations containing a local PDF file."""
        if extract_dropped_pdf(event.mimeData().urls()) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        """Keep accepting drag moves for local PDF files."""
        if extract_dropped_pdf(event.mimeData().urls()) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def _wire_processing_input_previews(self) -> None:
        for edit in (
            self._comp_in,
            self._p2i_in,
            self._pages_in,
            self._split_in,
            self._rot_in,
            self._reord_in,
            self._flat_in,
            self._wm_in,
            self._num_in,
        ):
            edit.textChanged.connect(self._on_proc_input_text_changed)

    def _on_proc_input_text_changed(self, text: str) -> None:
        cleaned = text.strip()
        if cleaned and Path(cleaned).suffix.lower() == ".pdf" and Path(cleaned).is_file():
            self._proc_preview_pane.load_pdf(cleaned)

    def _on_proc_pdf_dropped(self, pdf_path: Path) -> None:
        idx = self._tabs.currentIndex()
        in_map: dict[int, QLineEdit] = {
            1: self._comp_in,
            2: self._p2i_in,
            3: self._pages_in,
            4: self._split_in,
            5: self._rot_in,
            6: self._reord_in,
            7: self._flat_in,
            8: self._wm_in,
        }
        target = in_map.get(idx)
        if target is not None:
            target.setText(str(pdf_path))

    def _on_proc_pages_selected(self, spec: str) -> None:
        idx = self._tabs.currentIndex()
        if idx == 2:
            self._p2i_pages.setText(spec)
        elif idx == 3:
            self._pages_spec.setText(spec)
        elif idx == 4:
            self._split_ranges.setText(spec.replace(",", ";"))
        elif idx == 5:
            self._rot_pages.setText(spec)
        elif idx == 6:
            pages = self._proc_preview_pane.selected_pages_1based()
            if pages:
                self._reord_order.setText(",".join(str(p) for p in pages))
        elif idx == 8:
            self._wm_pages.setText(spec)
            self._num_pages.setText(spec)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        """Route dropped PDFs to the active Processing studio or a new Viewer document tab."""
        pdf_path = extract_dropped_pdf(event.mimeData().urls())
        if pdf_path is not None:
            event.acceptProposedAction()
            if self._tabs.currentIndex() >= 1:
                self._proc_preview_pane.load_pdf(pdf_path)
                self._on_proc_pdf_dropped(pdf_path)
            else:
                self.close_backstage()
                self._tabs.setCurrentIndex(0)
                try:
                    self._viewer_tab.open_document(pdf_path)
                except Exception as exc:
                    self._on_task_failed(str(exc))
            return
        super().dropEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Prompt for unsaved changes, persist preferences, and close all open PDF handles."""
        if not self._viewer_tab.confirm_unsaved_changes():
            event.ignore()
            return
        self._prefs.set_window_geometry(bytes(self.saveGeometry()))
        self._prefs.set_workspace_state(self._viewer_tab.save_workspace_state())
        self._proc_preview_pane.close_document()
        self._viewer_tab.close_all_documents(prompt=False)
        for snap in self._proc_temp_snapshots:
            if snap.exists():
                snap.unlink(missing_ok=True)
        self._proc_temp_snapshots.clear()
        super().closeEvent(event)


def main() -> int:
    """Launch the Pedro-Editor PySide6 MVP desktop application."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    if isinstance(app, QApplication):
        install_extended_tooltips(app)
    window = MainWindow()
    window.show()
    return app.exec()
