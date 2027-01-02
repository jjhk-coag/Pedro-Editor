"""PDF-XChange / Office inspired 'File' Backstage view (100% offline)."""

from __future__ import annotations

import contextlib
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.ui.extended_tooltips import set_extended_tooltip
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.preferences import ThemeMode
from pedro_editor.ui.theme import PROCESSING_TOOLTIP_DELAY_MS

# Standard page sizes in PDF points (width, height) portrait
_PAGE_FORMATS: tuple[tuple[str, float, float], ...] = (
    ("A4 (210×297 mm)", 595.28, 841.89),
    ("A3 (297×420 mm)", 841.89, 1190.55),
    ("A2 (420×594 mm)", 1190.55, 1683.78),
    ("A1 (594×841 mm)", 1683.78, 2383.94),
    ("A0 (841×1189 mm)", 2383.94, 3370.39),
    ("Letter (216×279 mm)", 612.0, 792.0),
)


class FileBackstageView(QWidget):
    """Full-window 'File' Backstage panel with crimson left rail and structured pages."""

    close_backstage_requested = Signal()
    open_file_requested = Signal()
    open_recent_requested = Signal(Path)
    save_copy_requested = Signal()
    save_as_requested = Signal()
    print_requested = Signal()
    process_current_requested = Signal()
    process_standalone_requested = Signal(int)
    new_blank_doc_requested = Signal(float, float, int)
    close_current_tab_requested = Signal()
    close_all_tabs_requested = Signal()
    theme_changed = Signal(object)
    language_changed = Signal(str)
    grid_mode_changed = Signal(str)
    experimental_native_toggled = Signal(bool)
    shortcuts_requested = Signal()

    def __init__(self, lang: str = DEFAULT_LANGUAGE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._dark = False
        self._doc_available = False
        self._recent_paths: list[Path] = []
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._build_ui()
        self.retranslate_ui(self._lang)
        self.apply_theme(False)
        self.set_document_available(False)

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(widget)
        return scroll

    def _make_rail_btn(self, *, checkable: bool = False) -> QPushButton:
        btn = QPushButton()
        btn.setProperty("backstageNav", True)
        btn.setCheckable(checkable)
        btn.setIconSize(QSize(18, 18))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left crimson rail (PDF-XChange style)
        rail = QWidget()
        rail.setObjectName("backstageRail")
        rail.setFixedWidth(258)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(8, 10, 8, 10)
        rail_layout.setSpacing(2)

        self._back_btn = self._make_rail_btn()
        self._back_btn.clicked.connect(self.close_backstage_requested.emit)
        rail_layout.addWidget(self._back_btn)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        self._nav_open_btn = self._make_rail_btn(checkable=True)
        self._nav_group.addButton(self._nav_open_btn, 0)
        self._nav_open_btn.setChecked(True)
        self._nav_open_btn.clicked.connect(lambda: self._pages.setCurrentIndex(0))
        rail_layout.addWidget(self._nav_open_btn)

        self._save_btn = self._make_rail_btn()
        self._save_btn.clicked.connect(self.save_copy_requested.emit)
        self._save_as_btn = self._make_rail_btn()
        self._save_as_btn.clicked.connect(self.save_as_requested.emit)
        self._print_btn = self._make_rail_btn()
        self._print_btn.clicked.connect(self.print_requested.emit)
        self._process_cur_btn = self._make_rail_btn()
        self._process_cur_btn.clicked.connect(self.process_current_requested.emit)
        rail_layout.addWidget(self._save_btn)
        rail_layout.addWidget(self._save_as_btn)
        rail_layout.addWidget(self._print_btn)
        rail_layout.addWidget(self._process_cur_btn)

        sep1 = QFrame()
        sep1.setFrameShape(QFrame.Shape.HLine)
        sep1.setStyleSheet("color: rgba(255,255,255,0.25);")
        rail_layout.addWidget(sep1)

        self._nav_new_btn = self._make_rail_btn(checkable=True)
        self._nav_group.addButton(self._nav_new_btn, 1)
        self._nav_new_btn.clicked.connect(lambda: self._pages.setCurrentIndex(1))
        self._nav_proc_btn = self._make_rail_btn(checkable=True)
        self._nav_group.addButton(self._nav_proc_btn, 2)
        self._nav_proc_btn.clicked.connect(lambda: self._pages.setCurrentIndex(2))
        self._nav_props_btn = self._make_rail_btn(checkable=True)
        self._nav_group.addButton(self._nav_props_btn, 3)
        self._nav_props_btn.clicked.connect(lambda: self._pages.setCurrentIndex(3))
        rail_layout.addWidget(self._nav_new_btn)
        rail_layout.addWidget(self._nav_proc_btn)
        rail_layout.addWidget(self._nav_props_btn)

        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet("color: rgba(255,255,255,0.25);")
        rail_layout.addWidget(sep2)

        self._close_doc_btn = self._make_rail_btn()
        self._close_doc_btn.clicked.connect(self.close_current_tab_requested.emit)
        self._close_all_btn = self._make_rail_btn()
        self._close_all_btn.clicked.connect(self.close_all_tabs_requested.emit)
        rail_layout.addWidget(self._close_doc_btn)
        rail_layout.addWidget(self._close_all_btn)

        rail_layout.addStretch(1)

        self._nav_prefs_btn = self._make_rail_btn(checkable=True)
        self._nav_group.addButton(self._nav_prefs_btn, 4)
        self._nav_prefs_btn.clicked.connect(lambda: self._pages.setCurrentIndex(4))
        rail_layout.addWidget(self._nav_prefs_btn)

        root.addWidget(rail)

        # Right stacked content pages
        self._pages = QStackedWidget()
        self._pages.addWidget(self._wrap_scroll(self._build_open_page()))
        self._pages.addWidget(self._wrap_scroll(self._build_new_doc_page()))
        self._pages.addWidget(self._wrap_scroll(self._build_processing_page()))
        self._pages.addWidget(self._wrap_scroll(self._build_props_page()))
        self._pages.addWidget(self._wrap_scroll(self._build_prefs_page()))
        root.addWidget(self._pages, stretch=1)

    def _build_open_page(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(18)

        # Middle column: Open actions
        mid = QWidget()
        mid.setFixedWidth(220)
        mid_l = QVBoxLayout(mid)
        mid_l.setContentsMargins(0, 0, 0, 0)
        mid_l.setSpacing(8)
        self._open_title = QLabel()
        self._open_title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        mid_l.addWidget(self._open_title)

        self._open_browse_btn = QPushButton()
        self._open_browse_btn.setProperty("primary", True)
        self._open_browse_btn.setIconSize(QSize(20, 20))
        self._open_browse_btn.clicked.connect(self.open_file_requested.emit)
        mid_l.addWidget(self._open_browse_btn)

        self._open_new_blank_btn = QPushButton()
        self._open_new_blank_btn.setIconSize(QSize(20, 20))
        self._open_new_blank_btn.clicked.connect(lambda: self.show_section(1))
        mid_l.addWidget(self._open_new_blank_btn)
        mid_l.addStretch(1)

        # Right column: Searchable Recent Files
        right = QWidget()
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(8)
        self._recent_title = QLabel()
        self._recent_title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        right_l.addWidget(self._recent_title)

        self._recent_search = QLineEdit()
        self._recent_search.textChanged.connect(self._filter_recent_files)
        right_l.addWidget(self._recent_search)

        self._recent_list = QListWidget()
        self._recent_list.itemActivated.connect(self._on_recent_item_activated)
        self._recent_list.itemClicked.connect(self._on_recent_item_activated)
        right_l.addWidget(self._recent_list, stretch=1)

        layout.addWidget(mid)
        layout.addWidget(right, stretch=1)
        return page

    def _build_new_doc_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        self._new_title = QLabel()
        self._new_title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        layout.addWidget(self._new_title)

        grp = QGroupBox()
        self._new_grp = grp
        form = QFormLayout(grp)

        self._fmt_combo = QComboBox()
        for label, w, h in _PAGE_FORMATS:
            self._fmt_combo.addItem(label, (w, h))
        form.addRow(self._make_plain_label("_fmt_lbl"), self._fmt_combo)

        self._orient_combo = QComboBox()
        form.addRow(self._make_plain_label("_orient_lbl"), self._orient_combo)

        self._new_pages_spin = QSpinBox()
        self._new_pages_spin.setRange(1, 200)
        self._new_pages_spin.setValue(1)
        form.addRow(self._make_plain_label("_pages_lbl"), self._new_pages_spin)

        self._create_blank_btn = QPushButton()
        self._create_blank_btn.setProperty("primary", True)
        self._create_blank_btn.clicked.connect(self._emit_new_blank)
        form.addRow("", self._create_blank_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _build_processing_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        self._proc_title = QLabel()
        self._proc_title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        layout.addWidget(self._proc_title)

        self._proc_desc = QLabel()
        self._proc_desc.setProperty("muted", True)
        self._proc_desc.setWordWrap(True)
        layout.addWidget(self._proc_desc)

        top_row = QHBoxLayout()
        self._proc_cur_action_btn = QPushButton()
        self._proc_cur_action_btn.setProperty("primary", True)
        self._proc_cur_action_btn.clicked.connect(self.process_current_requested.emit)
        self._proc_new_action_btn = QPushButton()
        self._proc_new_action_btn.clicked.connect(lambda: self.process_standalone_requested.emit(1))
        top_row.addWidget(self._proc_cur_action_btn)
        top_row.addWidget(self._proc_new_action_btn)
        top_row.addStretch(1)
        layout.addLayout(top_row)

        grid = QGridLayout()
        grid.setSpacing(8)
        self._proc_cards: list[tuple[QPushButton, str, str]] = []
        card_defs = (
            ("tab_compress", "compress", 1),
            ("tab_convert", "convert", 2),
            ("tab_pages", "pages", 3),
            ("tab_split_merge", "split_merge", 4),
            ("tab_rotate", "rotate", 5),
            ("tab_reorder", "reorder", 6),
            ("tab_flatten", "flatten", 7),
            ("tab_watermark", "watermark", 8),
        )
        for i, (key, icon_name, tool_idx) in enumerate(card_defs):
            btn = QPushButton()
            btn.setIconSize(QSize(24, 24))
            btn.setMinimumHeight(52)
            btn.setProperty("tooltipDelayMs", PROCESSING_TOOLTIP_DELAY_MS)
            btn.clicked.connect(
                lambda _chk=False, idx=tool_idx: self.process_standalone_requested.emit(idx)
            )
            grid.addWidget(btn, i // 2, i % 2)
            self._proc_cards.append((btn, key, icon_name))
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    def _build_props_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        self._props_title = QLabel()
        self._props_title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        layout.addWidget(self._props_title)

        grp = QGroupBox()
        self._props_grp = grp
        form = QFormLayout(grp)
        self._prop_fields: dict[str, QLabel] = {}
        for field_key in (
            "file",
            "path",
            "size",
            "pages",
            "page_size",
            "scale",
            "title",
            "author",
            "overlays",
        ):
            val_lbl = QLabel("—")
            val_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val_lbl.setWordWrap(True)
            self._prop_fields[field_key] = val_lbl
            form.addRow(self._make_plain_label(f"_prop_lbl_{field_key}"), val_lbl)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _build_prefs_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        self._prefs_title = QLabel()
        self._prefs_title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        layout.addWidget(self._prefs_title)

        grp = QGroupBox()
        self._prefs_grp = grp
        form = QFormLayout(grp)

        self._pref_theme_combo = QComboBox()
        self._pref_theme_combo.addItem("", ThemeMode.SYSTEM.value)
        self._pref_theme_combo.addItem("", ThemeMode.LIGHT.value)
        self._pref_theme_combo.addItem("", ThemeMode.DARK.value)
        self._pref_theme_combo.currentIndexChanged.connect(self._on_theme_selected)
        form.addRow(self._make_plain_label("_pref_theme_lbl"), self._pref_theme_combo)

        self._pref_lang_combo = QComboBox()
        self._pref_lang_combo.addItem("", "pl")
        self._pref_lang_combo.addItem("", "en")
        self._pref_lang_combo.currentIndexChanged.connect(self._on_lang_selected)
        form.addRow(self._make_plain_label("_pref_lang_lbl"), self._pref_lang_combo)

        self._pref_grid_combo = QComboBox()
        self._pref_grid_combo.addItem("", "object")
        self._pref_grid_combo.addItem("", "global")
        self._pref_grid_combo.currentIndexChanged.connect(self._on_grid_selected)
        form.addRow(self._make_plain_label("_pref_grid_lbl"), self._pref_grid_combo)

        self._pref_exp_native_cb = QCheckBox()
        self._pref_exp_native_cb.toggled.connect(self.experimental_native_toggled.emit)
        form.addRow("", self._pref_exp_native_cb)

        self._pref_exp_note = QLabel()
        self._pref_exp_note.setProperty("muted", True)
        self._pref_exp_note.setWordWrap(True)
        form.addRow("", self._pref_exp_note)

        self._pref_shortcuts_btn = QPushButton()
        self._pref_shortcuts_btn.clicked.connect(self.shortcuts_requested.emit)
        form.addRow("", self._pref_shortcuts_btn)

        layout.addWidget(grp)
        layout.addStretch(1)
        return page

    def _make_plain_label(self, attr_name: str) -> QLabel:
        lbl = QLabel()
        setattr(self, attr_name, lbl)
        return lbl

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def show_section(self, index: int) -> None:
        """Select a Backstage content page (0=Open, 1=New, 2=Processing, 3=Props, 4=Prefs)."""
        idx = max(0, min(4, int(index)))
        self._pages.setCurrentIndex(idx)
        btn = self._nav_group.button(idx)
        if btn is not None:
            btn.setChecked(True)

    def _apply_doc_action_state(
        self, btn: QPushButton, base_label_key: str, ext_key: str
    ) -> None:
        btn.setEnabled(self._doc_available)
        base_tip = self._t(base_label_key)
        if self._doc_available:
            btn.setToolTip(base_tip)
        else:
            reason = self._t("reason_no_document")
            btn.setToolTip(f"{base_tip}\n({self._t('disabled_reason_prefix')}: {reason})")
        set_extended_tooltip(btn, self._t(ext_key))

    def _refresh_doc_action_states(self) -> None:
        for btn, label_key, ext_key in (
            (self._save_btn, "bs_save_copy", "ext_tip_bs_save"),
            (self._save_as_btn, "bs_save_as", "ext_tip_bs_save_as"),
            (self._print_btn, "bs_print", "ext_tip_bs_print"),
            (self._process_cur_btn, "bs_process_current", "ext_tip_bs_proc_cur"),
            (self._proc_cur_action_btn, "bs_process_current", "ext_tip_bs_proc_cur"),
            (self._close_doc_btn, "bs_close_doc", "ext_tip_bs_close"),
            (self._close_all_btn, "bs_close_all", "ext_tip_bs_close_all"),
        ):
            self._apply_doc_action_state(btn, label_key, ext_key)

    def set_document_available(self, available: bool) -> None:
        """Enable or disable document-dependent Backstage actions with reason tooltips."""
        self._doc_available = bool(available)
        self._refresh_doc_action_states()

    def set_recent_files(self, paths: list[Path]) -> None:
        """Populate the searchable Recent Files list."""
        self._recent_paths = list(paths)
        self._filter_recent_files(self._recent_search.text())

    def set_document_properties(self, props: dict[str, str]) -> None:
        """Update the Document Properties read-only summary labels."""
        for key, lbl in self._prop_fields.items():
            lbl.setText(props.get(key, "—") or "—")

    def sync_preferences(
        self,
        *,
        theme_mode: ThemeMode,
        lang: str,
        grid_mode: str,
        experimental_native: bool,
    ) -> None:
        """Reflect current app preferences into Backstage controls without re-emitting signals."""
        for combo, val in (
            (self._pref_theme_combo, theme_mode.value),
            (self._pref_lang_combo, lang),
            (self._pref_grid_combo, grid_mode),
        ):
            idx = combo.findData(val)
            if idx >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)
        self._pref_exp_native_cb.blockSignals(True)
        self._pref_exp_native_cb.setChecked(experimental_native)
        self._pref_exp_native_cb.blockSignals(False)

    def apply_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._back_btn.setIcon(get_icon("back_arrow", dark=True, size=18))
        self._nav_open_btn.setIcon(get_icon("open", dark=True, size=18))
        self._save_btn.setIcon(get_icon("save", dark=True, size=18))
        self._save_as_btn.setIcon(get_icon("save_as", dark=True, size=18))
        self._print_btn.setIcon(get_icon("print", dark=True, size=18))
        self._process_cur_btn.setIcon(get_icon("process_save_as", dark=True, size=18))
        self._nav_new_btn.setIcon(get_icon("new_doc", dark=True, size=18))
        self._nav_proc_btn.setIcon(get_icon("processing_tab", dark=True, size=18))
        self._nav_props_btn.setIcon(get_icon("doc_props", dark=True, size=18))
        self._close_doc_btn.setIcon(get_icon("close_doc", dark=True, size=18))
        self._close_all_btn.setIcon(get_icon("close_all", dark=True, size=18))
        self._nav_prefs_btn.setIcon(get_icon("preferences", dark=True, size=18))

        self._open_browse_btn.setIcon(get_icon("folder", dark=self._dark, size=20))
        self._open_new_blank_btn.setIcon(get_icon("new_doc", dark=self._dark, size=20))
        for btn, _key, icon_name in self._proc_cards:
            btn.setIcon(get_icon(icon_name, dark=self._dark, size=22))

    def retranslate_ui(self, lang: str) -> None:
        self._lang = lang if lang in ("pl", "en") else "en"
        self._back_btn.setText(self._t("bs_back"))
        self._back_btn.setToolTip(f"{self._t('bs_back')} (Esc)")
        set_extended_tooltip(self._back_btn, self._t("ext_tip_bs_back"))
        self._nav_open_btn.setText(self._t("bs_open"))
        self._nav_open_btn.setToolTip(self._t("bs_open"))
        set_extended_tooltip(self._nav_open_btn, self._t("ext_tip_bs_open"))
        self._save_btn.setText(self._t("bs_save_copy"))
        self._save_as_btn.setText(self._t("bs_save_as"))
        self._print_btn.setText(self._t("bs_print"))
        self._process_cur_btn.setText(self._t("bs_process_current"))
        self._nav_new_btn.setText(self._t("bs_new_doc"))
        self._nav_new_btn.setToolTip(self._t("bs_new_doc"))
        set_extended_tooltip(self._nav_new_btn, self._t("ext_tip_bs_new"))
        self._nav_proc_btn.setText(self._t("bs_processing"))
        self._nav_proc_btn.setToolTip(self._t("bs_processing"))
        set_extended_tooltip(self._nav_proc_btn, self._t("ext_tip_bs_proc"))
        self._nav_props_btn.setText(self._t("bs_doc_props"))
        self._nav_props_btn.setToolTip(self._t("bs_doc_props"))
        set_extended_tooltip(self._nav_props_btn, self._t("ext_tip_bs_props"))
        self._close_doc_btn.setText(self._t("bs_close_doc"))
        self._close_all_btn.setText(self._t("bs_close_all"))
        self._nav_prefs_btn.setText(self._t("bs_preferences"))
        self._nav_prefs_btn.setToolTip(self._t("bs_preferences"))
        set_extended_tooltip(self._nav_prefs_btn, self._t("ext_tip_bs_prefs"))

        self._open_title.setText(self._t("bs_open"))
        self._open_browse_btn.setText(self._t("bs_browse"))
        self._open_browse_btn.setToolTip(f"{self._t('viewer_open_pdf')} (Ctrl+O)")
        set_extended_tooltip(self._open_browse_btn, self._t("ext_tip_open"))
        self._open_new_blank_btn.setText(self._t("bs_new_blank_quick"))
        self._open_new_blank_btn.setToolTip(self._t("bs_new_blank_quick"))
        set_extended_tooltip(self._open_new_blank_btn, self._t("ext_tip_bs_new"))
        self._recent_title.setText(self._t("bs_recent_files"))
        self._recent_search.setPlaceholderText(self._t("bs_recent_search"))

        self._new_title.setText(self._t("bs_new_doc"))
        self._new_grp.setTitle(self._t("bs_new_doc_group"))
        self._fmt_lbl.setText(self._t("bs_page_format"))
        self._orient_lbl.setText(self._t("bs_orientation"))
        self._pages_lbl.setText(self._t("bs_page_count"))
        cur_orient = self._orient_combo.currentData()
        self._orient_combo.blockSignals(True)
        self._orient_combo.clear()
        self._orient_combo.addItem(self._t("bs_portrait"), "portrait")
        self._orient_combo.addItem(self._t("bs_landscape"), "landscape")
        oi = self._orient_combo.findData(cur_orient)
        self._orient_combo.setCurrentIndex(oi if oi >= 0 else 0)
        self._orient_combo.blockSignals(False)
        self._create_blank_btn.setText(self._t("bs_create_open"))

        self._proc_title.setText(self._t("bs_processing"))
        self._proc_desc.setText(self._t("bs_processing_desc"))
        self._proc_cur_action_btn.setText(self._t("bs_process_current"))
        self._proc_new_action_btn.setText(self._t("bs_process_standalone"))
        self._proc_new_action_btn.setToolTip(self._t("bs_process_standalone"))
        set_extended_tooltip(self._proc_new_action_btn, self._t("ext_tip_bs_proc"))
        tip_map = {
            "tab_compress": "proc_tip_compress",
            "tab_convert": "proc_tip_convert",
            "tab_pages": "proc_tip_pages",
            "tab_split_merge": "proc_tip_split_merge",
            "tab_rotate": "proc_tip_rotate",
            "tab_reorder": "proc_tip_reorder",
            "tab_flatten": "proc_tip_flatten",
            "tab_watermark": "proc_tip_watermark",
        }
        for btn, key, _icon in self._proc_cards:
            btn.setText(self._t(key))
            if key in tip_map:
                desc = self._t(tip_map[key])
                btn.setToolTip(self._t(key))
                set_extended_tooltip(btn, desc)
        self._refresh_doc_action_states()

        self._props_title.setText(self._t("bs_doc_props"))
        self._props_grp.setTitle(self._t("bs_doc_props_group"))
        for key in self._prop_fields:
            lbl = getattr(self, f"_prop_lbl_{key}")
            lbl.setText(self._t(f"bs_prop_{key}"))

        self._prefs_title.setText(self._t("bs_preferences"))
        self._prefs_grp.setTitle(self._t("bs_preferences_group"))
        self._pref_theme_lbl.setText(self._t("bs_pref_theme"))
        self._pref_lang_lbl.setText(self._t("bs_pref_lang"))
        self._pref_grid_lbl.setText(self._t("bs_pref_grid"))

        for combo, pairs in (
            (
                self._pref_theme_combo,
                [
                    ("theme_system", ThemeMode.SYSTEM.value),
                    ("theme_light", ThemeMode.LIGHT.value),
                    ("theme_dark", ThemeMode.DARK.value),
                ],
            ),
            (self._pref_lang_combo, [("lang_pl", "pl"), ("lang_en", "en")]),
            (
                self._pref_grid_combo,
                [("grid_mode_object", "object"), ("grid_mode_global", "global")],
            ),
        ):
            cur = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for tk, dv in pairs:
                combo.addItem(self._t(tk), dv)
            ri = combo.findData(cur)
            combo.setCurrentIndex(ri if ri >= 0 else 0)
            combo.blockSignals(False)

        self._pref_exp_native_cb.setText(self._t("bs_exp_native_enable"))
        self._pref_exp_note.setText(self._t("bs_exp_native_note"))
        self._pref_shortcuts_btn.setText(self._t("shortcuts_btn"))

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    def _filter_recent_files(self, query: str) -> None:
        self._recent_list.clear()
        needle = query.strip().lower()
        for p in self._recent_paths:
            if needle and needle not in p.name.lower() and needle not in str(p).lower():
                continue
            item = QListWidgetItem(f"{p.name}  —  {p.parent}")
            item.setData(Qt.ItemDataRole.UserRole, str(p))
            item.setToolTip(str(p))
            item.setIcon(get_icon("viewer", dark=self._dark, size=18))
            self._recent_list.addItem(item)

    def _on_recent_item_activated(self, item: QListWidgetItem) -> None:
        raw = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(raw, str) and raw:
            self.open_recent_requested.emit(Path(raw))

    def _emit_new_blank(self) -> None:
        size = self._fmt_combo.currentData()
        if not isinstance(size, tuple) or len(size) != 2:
            w, h = 595.28, 841.89
        else:
            w, h = float(size[0]), float(size[1])
        if self._orient_combo.currentData() == "landscape":
            w, h = h, w
        pages = self._new_pages_spin.value()
        self.new_blank_doc_requested.emit(w, h, pages)

    def _on_theme_selected(self, _idx: int) -> None:
        raw = self._pref_theme_combo.currentData()
        if isinstance(raw, str):
            with contextlib.suppress(ValueError):
                self.theme_changed.emit(ThemeMode(raw))

    def _on_lang_selected(self, _idx: int) -> None:
        raw = self._pref_lang_combo.currentData()
        if isinstance(raw, str):
            self.language_changed.emit(raw)

    def _on_grid_selected(self, _idx: int) -> None:
        raw = self._pref_grid_combo.currentData()
        if isinstance(raw, str):
            self.grid_mode_changed.emit(raw)
