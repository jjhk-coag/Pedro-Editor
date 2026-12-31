"""PDF-XChange-style Stamp Manager & Builder dialog (100% offline)."""

from __future__ import annotations

from collections.abc import Callable
from io import BytesIO
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core.custom_stamps import CustomStampDefinition, CustomStampLibrary
from pedro_editor.core.stamps import (
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    get_preset_stamp_color,
    get_preset_stamp_text,
    render_stamp_image,
)
from pedro_editor.ui.i18n import tr


def _pil_to_qpixmap(pil_img: object) -> QPixmap:
    rgba = pil_img.convert("RGBA")  # type: ignore[attr-defined]
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


def _style_swatch_btn(btn: QPushButton, rgb: tuple[float, float, float]) -> None:
    c = QColor.fromRgbF(rgb[0], rgb[1], rgb[2])
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    fg = "#0F172A" if lum > 155 else "#FFFFFF"
    hx = c.name().upper()
    btn.setText(hx)
    btn.setStyleSheet(
        f"background-color: {hx}; color: {fg}; border: 1px solid #64748B; "
        f"border-radius: 4px; padding: 3px 8px; font-weight: 600;"
    )


class StampManagerDialog(QDialog):
    """Browse, create, rename, delete, recolor, and place preset & custom stamps."""

    def __init__(
        self,
        library: CustomStampLibrary,
        lang: str,
        *,
        has_selection: bool = False,
        on_create_from_selection: Callable[[], CustomStampDefinition | None] | None = None,
        on_activate_preset: Callable[[StampPreset], None] | None = None,
        on_activate_custom: Callable[[CustomStampDefinition], None] | None = None,
        on_place_spec: Callable[[StampSpec], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._library = library
        self._lang = lang
        self._on_create_from_selection = on_create_from_selection
        self._on_activate_preset = on_activate_preset
        self._on_activate_custom = on_activate_custom
        self._on_place_spec = on_place_spec

        self._text_color: tuple[float, float, float] = (0.10, 0.45, 0.22)
        self._img_recolor: tuple[float, float, float] = (0.12, 0.35, 0.78)
        self._img_replace_from: tuple[float, float, float] = (0.85, 0.12, 0.12)
        self._img_replace_to: tuple[float, float, float] = (0.12, 0.35, 0.85)

        self.setWindowTitle(tr("viewer_stamp_mgr_title", lang))
        self.resize(820, 560)

        root = QHBoxLayout(self)
        root.setSpacing(12)

        # ---------------- Left Pane: Palette ----------------
        left = QVBoxLayout()
        left_tabs = QTabWidget()

        self._preset_list = QListWidget()
        self._preset_list.setIconSize(QSize(130, 50))
        self._preset_list.setSpacing(3)
        left_tabs.addTab(self._preset_list, tr("viewer_stamp_preset_section", lang))

        self._custom_list = QListWidget()
        self._custom_list.setIconSize(QSize(130, 50))
        self._custom_list.setSpacing(3)
        left_tabs.addTab(self._custom_list, tr("viewer_stamp_custom_section", lang))
        self._left_tabs = left_tabs
        left.addWidget(left_tabs, stretch=1)

        left_btns = QHBoxLayout()
        self._use_btn = QPushButton(tr("viewer_stamp_mgr_use", lang))
        self._use_btn.setProperty("primary", True)
        self._rename_btn = QPushButton(tr("viewer_stamp_mgr_rename", lang))
        self._delete_btn = QPushButton(tr("viewer_delete_short", lang))
        left_btns.addWidget(self._use_btn)
        left_btns.addWidget(self._rename_btn)
        left_btns.addWidget(self._delete_btn)
        left.addLayout(left_btns)

        self._from_sel_btn = QPushButton(tr("viewer_stamp_from_selection", lang))
        self._from_sel_btn.setEnabled(has_selection and on_create_from_selection is not None)
        left.addWidget(self._from_sel_btn)

        root.addLayout(left, stretch=4)

        # ---------------- Right Pane: Builder ----------------
        right_tabs = QTabWidget()

        # Tab 1: Text Stamp Builder
        text_tab = QWidget()
        t_lay = QVBoxLayout(text_tab)
        t_form = QFormLayout()
        self._txt_name_edit = QLineEdit()
        self._txt_title_edit = QLineEdit("ZATWIERDZONO" if lang.startswith("pl") else "APPROVED")
        self._txt_subtitle_edit = QLineEdit()
        self._txt_signer_edit = QLineEdit()
        self._txt_date_cb = QCheckBox(tr("viewer_stamp_include_date", lang))
        self._txt_date_cb.setChecked(True)
        self._txt_color_btn = QPushButton()
        _style_swatch_btn(self._txt_color_btn, self._text_color)
        self._txt_w_spin = QDoubleSpinBox()
        self._txt_w_spin.setRange(24.0, 600.0)
        self._txt_w_spin.setValue(180.0)
        self._txt_w_spin.setSuffix(" pt")
        self._txt_h_spin = QDoubleSpinBox()
        self._txt_h_spin.setRange(16.0, 400.0)
        self._txt_h_spin.setValue(72.0)
        self._txt_h_spin.setSuffix(" pt")
        t_sz_row = QHBoxLayout()
        t_sz_row.addWidget(self._txt_w_spin)
        t_sz_row.addWidget(self._txt_h_spin)
        t_form.addRow(tr("viewer_stamp_mgr_name", lang), self._txt_name_edit)
        t_form.addRow(tr("viewer_stamp_text", lang), self._txt_title_edit)
        t_form.addRow(tr("viewer_stamp_mgr_subtitle", lang), self._txt_subtitle_edit)
        t_form.addRow(tr("viewer_stamp_signer", lang), self._txt_signer_edit)
        t_form.addRow("", self._txt_date_cb)
        t_form.addRow(tr("viewer_stamp_color", lang), self._txt_color_btn)
        t_form.addRow(tr("viewer_stamp_size", lang), t_sz_row)
        t_lay.addLayout(t_form)

        t_prev_grp = QGroupBox(tr("viewer_stamp_mgr_preview", lang))
        tp_lay = QVBoxLayout(t_prev_grp)
        self._txt_preview = QLabel()
        self._txt_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._txt_preview.setMinimumHeight(110)
        tp_lay.addWidget(self._txt_preview)
        t_lay.addWidget(t_prev_grp, stretch=1)

        t_btns = QHBoxLayout()
        self._txt_save_btn = QPushButton(tr("viewer_stamp_mgr_save", lang))
        self._txt_save_btn.setProperty("primary", True)
        self._txt_place_btn = QPushButton(tr("viewer_stamp_mgr_place", lang))
        t_btns.addWidget(self._txt_save_btn)
        t_btns.addWidget(self._txt_place_btn)
        t_lay.addLayout(t_btns)
        right_tabs.addTab(text_tab, tr("viewer_stamp_mgr_tab_text", lang))

        # Tab 2: Image / SVG Builder with Recolor & Replace Color
        img_tab = QWidget()
        i_lay = QVBoxLayout(img_tab)
        i_form = QFormLayout()
        self._img_name_edit = QLineEdit()
        img_path_row = QHBoxLayout()
        self._img_path_edit = QLineEdit()
        self._img_browse_btn = QPushButton(tr("btn_browse", lang))
        img_path_row.addWidget(self._img_path_edit, stretch=1)
        img_path_row.addWidget(self._img_browse_btn)
        self._img_w_spin = QDoubleSpinBox()
        self._img_w_spin.setRange(24.0, 600.0)
        self._img_w_spin.setValue(180.0)
        self._img_w_spin.setSuffix(" pt")
        self._img_h_spin = QDoubleSpinBox()
        self._img_h_spin.setRange(16.0, 400.0)
        self._img_h_spin.setValue(72.0)
        self._img_h_spin.setSuffix(" pt")
        i_sz_row = QHBoxLayout()
        i_sz_row.addWidget(self._img_w_spin)
        i_sz_row.addWidget(self._img_h_spin)

        self._img_recolor_cb = QCheckBox(tr("viewer_stamp_recolor", lang))
        self._img_recolor_btn = QPushButton()
        _style_swatch_btn(self._img_recolor_btn, self._img_recolor)

        self._img_replace_cb = QCheckBox(tr("viewer_stamp_replace_color", lang))
        self._img_replace_from_btn = QPushButton()
        self._img_replace_to_btn = QPushButton()
        _style_swatch_btn(self._img_replace_from_btn, self._img_replace_from)
        _style_swatch_btn(self._img_replace_to_btn, self._img_replace_to)
        rep_row = QHBoxLayout()
        rep_row.addWidget(QLabel(tr("viewer_stamp_replace_from", lang)))
        rep_row.addWidget(self._img_replace_from_btn)
        rep_row.addWidget(QLabel(tr("viewer_stamp_replace_to", lang)))
        rep_row.addWidget(self._img_replace_to_btn)
        self._img_tol_spin = QSpinBox()
        self._img_tol_spin.setRange(5, 80)
        self._img_tol_spin.setValue(25)
        self._img_tol_spin.setSuffix("%")

        i_form.addRow(tr("viewer_stamp_mgr_name", lang), self._img_name_edit)
        i_form.addRow(tr("viewer_stamp_image_path", lang), img_path_row)
        i_form.addRow(tr("viewer_stamp_size", lang), i_sz_row)
        i_form.addRow(self._img_recolor_cb, self._img_recolor_btn)
        i_form.addRow(self._img_replace_cb, rep_row)
        i_form.addRow(tr("viewer_stamp_replace_tol", lang), self._img_tol_spin)
        i_lay.addLayout(i_form)

        i_prev_grp = QGroupBox(tr("viewer_stamp_mgr_preview", lang))
        ip_lay = QVBoxLayout(i_prev_grp)
        self._img_preview = QLabel()
        self._img_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_preview.setMinimumHeight(110)
        ip_lay.addWidget(self._img_preview)
        i_lay.addWidget(i_prev_grp, stretch=1)

        self._img_save_btn = QPushButton(tr("viewer_stamp_mgr_save", lang))
        self._img_save_btn.setProperty("primary", True)
        i_lay.addWidget(self._img_save_btn)
        right_tabs.addTab(img_tab, tr("viewer_stamp_mgr_tab_file", lang))

        root.addLayout(self._wrap_right(right_tabs), stretch=5)

        self._populate_presets()
        self._populate_customs()
        self._connect_signals()
        self._update_text_preview()

    @staticmethod
    def _wrap_right(widget: QWidget) -> QVBoxLayout:
        lay = QVBoxLayout()
        lay.addWidget(widget, stretch=1)
        return lay

    def _connect_signals(self) -> None:
        self._use_btn.clicked.connect(self._on_use_clicked)
        self._rename_btn.clicked.connect(self._on_rename_clicked)
        self._delete_btn.clicked.connect(self._on_delete_clicked)
        self._from_sel_btn.clicked.connect(self._on_from_selection_clicked)
        self._preset_list.itemDoubleClicked.connect(lambda _it: self._on_use_clicked())
        self._custom_list.itemDoubleClicked.connect(lambda _it: self._on_use_clicked())

        self._txt_color_btn.clicked.connect(self._pick_text_color)
        for ed in (self._txt_title_edit, self._txt_subtitle_edit, self._txt_signer_edit):
            ed.textChanged.connect(self._update_text_preview)
        self._txt_date_cb.toggled.connect(self._update_text_preview)
        self._txt_w_spin.valueChanged.connect(self._update_text_preview)
        self._txt_h_spin.valueChanged.connect(self._update_text_preview)
        self._txt_save_btn.clicked.connect(self._save_text_stamp)
        self._txt_place_btn.clicked.connect(self._place_text_stamp)

        self._img_browse_btn.clicked.connect(self._browse_image)
        self._img_path_edit.textChanged.connect(self._update_image_preview)
        self._img_w_spin.valueChanged.connect(self._update_image_preview)
        self._img_h_spin.valueChanged.connect(self._update_image_preview)
        self._img_recolor_cb.toggled.connect(self._update_image_preview)
        self._img_replace_cb.toggled.connect(self._update_image_preview)
        self._img_tol_spin.valueChanged.connect(self._update_image_preview)
        self._img_recolor_btn.clicked.connect(lambda: self._pick_img_color("recolor"))
        self._img_replace_from_btn.clicked.connect(lambda: self._pick_img_color("from"))
        self._img_replace_to_btn.clicked.connect(lambda: self._pick_img_color("to"))
        self._img_save_btn.clicked.connect(self._save_image_stamp)

    def _populate_presets(self) -> None:
        self._preset_list.clear()
        for preset in StampPreset:
            spec = StampSpec(
                kind=StampKind.PRESET,
                preset=preset,
                lang=self._lang,
                color=get_preset_stamp_color(preset),
                placement=StampPlacement(page_number=1, x=0, y=0, width=160, height=58),
            )
            pm = _pil_to_qpixmap(render_stamp_image(spec, dpi=96))
            it = QListWidgetItem(
                QIcon(pm), get_preset_stamp_text(preset, self._lang)
            )
            it.setData(Qt.ItemDataRole.UserRole, preset)
            self._preset_list.addItem(it)

    def _populate_customs(self) -> None:
        self._custom_list.clear()
        for cs in self._library.list_stamps():
            icon = QIcon()
            if cs.image_path.is_file():
                try:
                    spec = StampSpec(
                        kind=StampKind.IMAGE,
                        image_path=cs.image_path,
                        placement=StampPlacement(
                            page_number=1,
                            x=0,
                            y=0,
                            width=cs.default_width_pt,
                            height=cs.default_height_pt,
                        ),
                    )
                    pm = _pil_to_qpixmap(render_stamp_image(spec, dpi=72))
                    icon = QIcon(pm)
                except Exception:
                    pass
            it = QListWidgetItem(icon, cs.name)
            it.setData(Qt.ItemDataRole.UserRole, cs)
            self._custom_list.addItem(it)

    def _build_text_spec(self) -> StampSpec | None:
        title = self._txt_title_edit.text().strip()
        if not title:
            return None
        return StampSpec(
            kind=StampKind.TEXT,
            text=title,
            subtitle=self._txt_subtitle_edit.text().strip() or None,
            signer=self._txt_signer_edit.text().strip() or None,
            include_date=self._txt_date_cb.isChecked(),
            color=self._text_color,
            lang=self._lang,
            placement=StampPlacement(
                page_number=1,
                x=0,
                y=0,
                width=self._txt_w_spin.value(),
                height=self._txt_h_spin.value(),
                opacity=0.92,
            ),
        )

    def _build_image_spec(self) -> StampSpec | None:
        p_text = self._img_path_edit.text().strip()
        if not p_text:
            return None
        path = Path(p_text)
        if not path.is_file():
            return None
        return StampSpec(
            kind=StampKind.IMAGE,
            image_path=path,
            recolor=self._img_recolor if self._img_recolor_cb.isChecked() else None,
            replace_from_color=(
                self._img_replace_from if self._img_replace_cb.isChecked() else None
            ),
            replace_to_color=self._img_replace_to if self._img_replace_cb.isChecked() else None,
            replace_tolerance=self._img_tol_spin.value() / 100.0,
            placement=StampPlacement(
                page_number=1,
                x=0,
                y=0,
                width=self._img_w_spin.value(),
                height=self._img_h_spin.value(),
                opacity=1.0,
            ),
        )

    def _update_text_preview(self) -> None:
        spec = self._build_text_spec()
        if spec is None:
            self._txt_preview.clear()
            return
        pm = _pil_to_qpixmap(render_stamp_image(spec, dpi=120))
        self._txt_preview.setPixmap(
            pm.scaled(
                280,
                120,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _update_image_preview(self) -> None:
        spec = self._build_image_spec()
        if spec is None:
            self._img_preview.clear()
            return
        try:
            pm = _pil_to_qpixmap(render_stamp_image(spec, dpi=120))
            self._img_preview.setPixmap(
                pm.scaled(
                    280,
                    120,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        except Exception:
            self._img_preview.clear()

    def _pick_text_color(self) -> None:
        chosen = QColorDialog.getColor(
            QColor.fromRgbF(*self._text_color), self, tr("viewer_choose_color", self._lang)
        )
        if chosen.isValid():
            self._text_color = (chosen.redF(), chosen.greenF(), chosen.blueF())
            _style_swatch_btn(self._txt_color_btn, self._text_color)
            self._update_text_preview()

    def _pick_img_color(self, slot: str) -> None:
        cur = (
            self._img_recolor
            if slot == "recolor"
            else (self._img_replace_from if slot == "from" else self._img_replace_to)
        )
        chosen = QColorDialog.getColor(
            QColor.fromRgbF(*cur), self, tr("viewer_choose_color", self._lang)
        )
        if not chosen.isValid():
            return
        rgb = (chosen.redF(), chosen.greenF(), chosen.blueF())
        if slot == "recolor":
            self._img_recolor = rgb
            _style_swatch_btn(self._img_recolor_btn, rgb)
            self._img_recolor_cb.setChecked(True)
        elif slot == "from":
            self._img_replace_from = rgb
            _style_swatch_btn(self._img_replace_from_btn, rgb)
            self._img_replace_cb.setChecked(True)
        else:
            self._img_replace_to = rgb
            _style_swatch_btn(self._img_replace_to_btn, rgb)
            self._img_replace_cb.setChecked(True)
        self._update_image_preview()

    def _browse_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("viewer_stamp_choose_image", self._lang),
            "",
            "Images (*.png *.jpg *.jpeg *.svg *.bmp *.webp *.tif *.tiff)",
        )
        if path:
            self._img_path_edit.setText(path)
            if not self._img_name_edit.text().strip():
                self._img_name_edit.setText(Path(path).stem)

    def _save_text_stamp(self) -> CustomStampDefinition | None:
        spec = self._build_text_spec()
        if spec is None:
            return None
        name = self._txt_name_edit.text().strip() or (spec.text or "Stamp")
        img = render_stamp_image(spec, dpi=240)
        buf = BytesIO()
        img.save(buf, format="PNG")
        defn = self._library.save_stamp_from_png_bytes(
            name,
            buf.getvalue(),
            default_width_pt=spec.placement.width,
            default_height_pt=spec.placement.height,
        )
        self._populate_customs()
        self._left_tabs.setCurrentIndex(1)
        return defn

    def _place_text_stamp(self) -> None:
        spec = self._build_text_spec()
        if spec is not None and self._on_place_spec is not None:
            self._on_place_spec(spec)
            self.accept()

    def _save_image_stamp(self) -> CustomStampDefinition | None:
        spec = self._build_image_spec()
        if spec is None:
            return None
        assert spec.image_path is not None
        name = self._img_name_edit.text().strip() or spec.image_path.stem
        if spec.recolor is not None or (
            spec.replace_from_color is not None and spec.replace_to_color is not None
        ):
            img = render_stamp_image(spec, dpi=240)
            buf = BytesIO()
            img.save(buf, format="PNG")
            defn = self._library.save_stamp_from_png_bytes(
                name,
                buf.getvalue(),
                default_width_pt=spec.placement.width,
                default_height_pt=spec.placement.height,
            )
        else:
            defn = self._library.save_stamp_from_file(
                name,
                spec.image_path,
                default_width_pt=spec.placement.width,
                default_height_pt=spec.placement.height,
            )
        self._populate_customs()
        self._left_tabs.setCurrentIndex(1)
        return defn

    def _on_use_clicked(self) -> None:
        if self._left_tabs.currentIndex() == 0:
            cur = self._preset_list.currentItem()
            if cur is None:
                return
            preset = cur.data(Qt.ItemDataRole.UserRole)
            if isinstance(preset, StampPreset) and self._on_activate_preset is not None:
                self._on_activate_preset(preset)
                self.accept()
        else:
            cur = self._custom_list.currentItem()
            if cur is None:
                return
            cs = cur.data(Qt.ItemDataRole.UserRole)
            if isinstance(cs, CustomStampDefinition) and self._on_activate_custom is not None:
                self._on_activate_custom(cs)
                self.accept()

    def _on_rename_clicked(self) -> None:
        cur = self._custom_list.currentItem()
        if cur is None:
            return
        cs = cur.data(Qt.ItemDataRole.UserRole)
        if not isinstance(cs, CustomStampDefinition):
            return
        new_name, ok = QInputDialog.getText(
            self,
            tr("viewer_stamp_mgr_rename", self._lang),
            tr("viewer_stamp_mgr_name", self._lang),
            text=cs.name,
        )
        if not ok or not new_name.strip() or new_name.strip() == cs.name:
            return
        try:
            self._library.rename_stamp(cs.name, new_name.strip())
            self._populate_customs()
        except Exception as exc:
            QMessageBox.warning(self, tr("error_title", self._lang), str(exc))

    def _on_delete_clicked(self) -> None:
        cur = self._custom_list.currentItem()
        if cur is None:
            return
        cs = cur.data(Qt.ItemDataRole.UserRole)
        if isinstance(cs, CustomStampDefinition):
            self._library.delete_stamp(cs.name)
            self._populate_customs()

    def _on_from_selection_clicked(self) -> None:
        if self._on_create_from_selection is None:
            return
        defn = self._on_create_from_selection()
        if defn is not None:
            self._populate_customs()
            self._left_tabs.setCurrentIndex(1)
