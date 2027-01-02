"""Interactive A1/A0 PDF Viewer & Editor tab with Undo/Redo, annotations, and dockable panels."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QCursor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QShortcut,
    QTextCharFormat,
    QUndoCommand,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStyleOptionGraphicsItem,
    QTabBar,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core import (
    AnnotationKind,
    AnnotationSpec,
    BookmarkEntry,
    CustomShapeDefinition,
    CustomShapeLibrary,
    CustomStampDefinition,
    CustomStampLibrary,
    InvalidInputError,
    LabelBorderStyle,
    LabelShape,
    LabelStyle,
    LineEndStyle,
    LineStyle,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    NativeObjectEdit,
    NativeObjectKind,
    NativePdfObject,
    OperationResult,
    Point2D,
    RedactionBox,
    ScaleCalibration,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    TextAlign,
    detect_native_page_objects,
    effective_line_caps,
    evaluate_measurement,
    get_preset_stamp_color,
    get_preset_stamp_text,
    instantiate_custom_shape_points,
    normalize_custom_shape_points,
    rect_box_corners,
    regular_polygon_points,
    resize_measurement_to_length,
)
from pedro_editor.core.native_objects import extract_native_image_png
from pedro_editor.ui.color_picker_widget import (
    DualColorControl,
    RecentColorsStrip,
    show_color_menu_with_recents,
)
from pedro_editor.ui.extended_tooltips import set_extended_tooltip
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.preferences import AppPreferences
from pedro_editor.ui.ribbon_widgets import (
    RibbonGroup,
    configure_compact_ribbon_button,
    configure_large_ribbon_button,
)
from pedro_editor.ui.viewer.canvas import (
    PdfCanvasView,
    ViewerMode,
    evict_async_pdf_cache,
    extract_dropped_pdf,
)
from pedro_editor.ui.viewer.document_session import DocumentSession, SessionSnapshot
from pedro_editor.ui.viewer.shape_dialog import ExactShapeDialog
from pedro_editor.ui.viewer.stamp_manager_dialog import StampManagerDialog
from pedro_editor.ui.viewer.thumbnails import ThumbnailSidebar
from pedro_editor.ui.viewer.tile_cache import PdfTileCache
from pedro_editor.ui.viewer.transform_handles import GridSnapMode
from pedro_editor.ui.worker import CoreTaskWorker

_SCALE_PRESETS: tuple[float, ...] = (1.0, 20.0, 50.0, 100.0, 200.0, 500.0)

_LABEL_SHAPE_I18N: tuple[tuple[LabelShape, str], ...] = (
    (LabelShape.RECT, "viewer_label_shape_rect"),
    (LabelShape.ROUNDED, "viewer_label_shape_rounded"),
    (LabelShape.PILL, "viewer_label_shape_pill"),
    (LabelShape.HEXAGON, "viewer_label_shape_hexagon"),
    (LabelShape.BUBBLE, "viewer_label_shape_bubble"),
    (LabelShape.UNDERLINE_ONLY, "viewer_label_shape_underline_only"),
    (LabelShape.NONE, "viewer_label_shape_none"),
)

_LABEL_BORDER_I18N: tuple[tuple[LabelBorderStyle, str], ...] = (
    (LabelBorderStyle.NONE, "viewer_border_none"),
    (LabelBorderStyle.SOLID, "viewer_border_solid"),
    (LabelBorderStyle.DASHED, "viewer_border_dashed"),
    (LabelBorderStyle.DOTTED, "viewer_border_dotted"),
    (LabelBorderStyle.DOUBLE, "viewer_border_double"),
)

_LINE_END_CAP_I18N: tuple[tuple[LineEndStyle, str], ...] = (
    (LineEndStyle.NONE, "viewer_cap_none"),
    (LineEndStyle.BUTT, "viewer_cap_butt"),
    (LineEndStyle.CLOSED_ARROW, "viewer_cap_closed_arrow"),
    (LineEndStyle.OPEN_ARROW, "viewer_cap_open_arrow"),
    (LineEndStyle.TICK, "viewer_cap_tick"),
    (LineEndStyle.DOT, "viewer_cap_dot"),
    (LineEndStyle.DIAMOND, "viewer_cap_diamond"),
)


def _configure_compact_combo(combo: QComboBox) -> QComboBox:
    """Configure a QComboBox to stay crisp inside the 348 px Properties dock."""
    combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    combo.setSizeAdjustPolicy(
        QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    )
    combo.setMinimumContentsLength(6)
    combo.setMinimumWidth(0)
    combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return combo


def _configure_compact_spin(spin: QSpinBox | QDoubleSpinBox) -> QSpinBox | QDoubleSpinBox:
    """Configure a SpinBox to fit cleanly inside narrow forms and obey FocusOnlyWheelFilter."""
    spin.setMinimumWidth(0)
    spin.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return spin


def _set_form_row_visible(
    form: QFormLayout,
    field: QWidget,
    visible: bool,
    label: QWidget | None = None,
) -> None:
    """Show/hide a QFormLayout row without leaving empty vertical spacing gaps."""
    setter = getattr(form, "setRowVisible", None)
    if callable(setter):
        setter(field, visible)
    else:
        if label is not None:
            label.setVisible(visible)
        field.setVisible(visible)


def _style_swatch_button(
    btn: QPushButton,
    rgb: tuple[float, float, float],
    *,
    text_override: str | None = None,
    disabled_no_bg: bool = False,
) -> None:
    """Apply crisp high-contrast color swatch styling safe for both Light and Dark themes."""
    if disabled_no_bg:
        btn.setText(text_override or "")
        btn.setStyleSheet(
            "background-color: transparent; border: 1px dashed #64748B; "
            "border-radius: 4px; padding: 3px 8px; font-weight: 500;"
        )
        return
    c = QColor.fromRgbF(rgb[0], rgb[1], rgb[2])
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    fg = "#0F172A" if lum > 155 else "#FFFFFF"
    hx = c.name().upper()
    btn.setText(text_override if text_override is not None else hx)
    btn.setStyleSheet(
        f"background-color: {hx}; color: {fg}; border: 1px solid #64748B; "
        f"border-radius: 4px; padding: 3px 8px; font-weight: 600;"
    )


@dataclass(frozen=True)
class _CopiedVisualStyle:
    """Visual style snapshot copied with Ctrl+Shift+C and applied with Ctrl+Shift+V."""

    source_kind: str
    color: tuple[float, float, float]
    line_width: float
    line_style: LineStyle
    opacity: float
    label_style: LabelStyle
    end_cap: LineEndStyle | None = None
    line_start_cap: LineEndStyle | None = None
    line_end_cap: LineEndStyle | None = None
    fill_color: tuple[float, float, float] | None = None
    bg_opacity: float | None = None
    font_family: str | None = None
    font_size: float | None = None
    bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None
    text_align: TextAlign | None = None


class _LabelStyleEditorGroup(QGroupBox):
    """Compact 348 px-safe editor for :class:`LabelStyle` (measurements, lines, text boxes)."""

    style_changed = Signal(object)
    reset_position_requested = Signal()

    def __init__(
        self,
        *,
        mode: str = "measurement",
        preferences: AppPreferences | None = None,
        lang: str = DEFAULT_LANGUAGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._mode = mode
        self._prefs = preferences
        self._lang = lang
        self._syncing = False
        self._style = LabelStyle()
        self._line_color: tuple[float, float, float] = (0.85, 0.12, 0.12)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._form = QFormLayout(self)
        self._form.setContentsMargins(6, 6, 8, 6)
        self._form.setHorizontalSpacing(6)
        self._form.setVerticalSpacing(5)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Shape (all 7 LabelShapes)
        self._shape_lbl = QLabel()
        self.shape_combo = _configure_compact_combo(QComboBox())
        for shape, _key in _LABEL_SHAPE_I18N:
            self.shape_combo.addItem("", shape)
        self._form.addRow(self._shape_lbl, self.shape_combo)

        # Overall label opacity (5%-100%)
        self._opacity_lbl = QLabel()
        self.opacity_spin = QSpinBox()
        self.opacity_spin.setRange(5, 100)
        self.opacity_spin.setSingleStep(5)
        self.opacity_spin.setValue(100)
        self.opacity_spin.setSuffix("%")
        _configure_compact_spin(self.opacity_spin)
        self._form.addRow(self._opacity_lbl, self.opacity_spin)

        # Background toggle (bg_enabled) + Bg color swatch
        self.bg_cb = QCheckBox()
        self.bg_cb.setChecked(True)
        self.bg_cb.setStyleSheet("QCheckBox { background-color: transparent; }")
        self.bg_color_btn = QPushButton()
        self.bg_color_btn.setMinimumWidth(0)
        self.bg_color_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._form.addRow(self.bg_cb, self.bg_color_btn)

        # Background opacity (0%-100%)
        self._bg_opacity_lbl = QLabel()
        self.bg_opacity_spin = QSpinBox()
        self.bg_opacity_spin.setRange(0, 100)
        self.bg_opacity_spin.setSingleStep(5)
        self.bg_opacity_spin.setValue(93)
        self.bg_opacity_spin.setSuffix("%")
        _configure_compact_spin(self.bg_opacity_spin)
        self._form.addRow(self._bg_opacity_lbl, self.bg_opacity_spin)

        # Border style (all 5 LabelBorderStyles)
        self._border_style_lbl = QLabel()
        self.border_style_combo = _configure_compact_combo(QComboBox())
        for bstyle, _key in _LABEL_BORDER_I18N:
            self.border_style_combo.addItem("", bstyle)
        self._form.addRow(self._border_style_lbl, self.border_style_combo)

        # Border width (0.5-6.0 pt)
        self._border_width_lbl = QLabel()
        self.border_width_spin = QDoubleSpinBox()
        self.border_width_spin.setRange(0.5, 6.0)
        self.border_width_spin.setDecimals(1)
        self.border_width_spin.setSingleStep(0.5)
        self.border_width_spin.setValue(1.0)
        self.border_width_spin.setSuffix(" pt")
        _configure_compact_spin(self.border_width_spin)
        self._form.addRow(self._border_width_lbl, self.border_width_spin)

        # Border color + quick reset-to-line-color button
        self._border_color_lbl = QLabel()
        self._border_color_row = QWidget()
        bc_l = QHBoxLayout(self._border_color_row)
        bc_l.setContentsMargins(0, 0, 0, 0)
        bc_l.setSpacing(4)
        self.border_color_btn = QPushButton()
        self.border_color_btn.setMinimumWidth(0)
        self.border_color_reset_btn = QToolButton()
        self.border_color_reset_btn.setText("↺")
        self.border_color_reset_btn.setProperty("compactIcon", True)
        self.border_color_reset_btn.setFixedSize(26, 26)
        bc_l.addWidget(self.border_color_btn, stretch=1)
        bc_l.addWidget(self.border_color_reset_btn)
        self._form.addRow(self._border_color_lbl, self._border_color_row)

        # Text color + quick reset-to-line-color button
        self._text_color_lbl = QLabel()
        self._text_color_row = QWidget()
        tc_l = QHBoxLayout(self._text_color_row)
        tc_l.setContentsMargins(0, 0, 0, 0)
        tc_l.setSpacing(4)
        self.text_color_btn = QPushButton()
        self.text_color_btn.setMinimumWidth(0)
        self.text_color_reset_btn = QToolButton()
        self.text_color_reset_btn.setText("↺")
        self.text_color_reset_btn.setProperty("compactIcon", True)
        self.text_color_reset_btn.setFixedSize(26, 26)
        tc_l.addWidget(self.text_color_btn, stretch=1)
        tc_l.addWidget(self.text_color_reset_btn)
        self._form.addRow(self._text_color_lbl, self._text_color_row)

        # Font size (6-36 pt) + Bold / Italic toggles on one compact row
        self._font_lbl = QLabel()
        self._font_row = QWidget()
        f_l = QHBoxLayout(self._font_row)
        f_l.setContentsMargins(0, 0, 0, 0)
        f_l.setSpacing(4)
        self.font_size_spin = QDoubleSpinBox()
        self.font_size_spin.setRange(6.0, 36.0)
        self.font_size_spin.setDecimals(1)
        self.font_size_spin.setSingleStep(0.5)
        self.font_size_spin.setValue(9.5)
        self.font_size_spin.setSuffix(" pt")
        _configure_compact_spin(self.font_size_spin)
        self.bold_btn = QToolButton()
        self.bold_btn.setText("B")
        self.bold_btn.setCheckable(True)
        self.bold_btn.setProperty("compactIcon", True)
        self.bold_btn.setFixedSize(26, 26)
        bf = self.bold_btn.font()
        bf.setBold(True)
        self.bold_btn.setFont(bf)
        self.italic_btn = QToolButton()
        self.italic_btn.setText("I")
        self.italic_btn.setCheckable(True)
        self.italic_btn.setProperty("compactIcon", True)
        self.italic_btn.setFixedSize(26, 26)
        itf = self.italic_btn.font()
        itf.setItalic(True)
        self.italic_btn.setFont(itf)
        f_l.addWidget(self.font_size_spin, stretch=1)
        f_l.addWidget(self.bold_btn)
        f_l.addWidget(self.italic_btn)
        self._form.addRow(self._font_lbl, self._font_row)

        # Full-row checkboxes + label rotation + reset position button
        self.align_cb = QCheckBox()
        self.align_cb.setStyleSheet("QCheckBox { background-color: transparent; }")
        self._form.addRow(self.align_cb)

        self._rotation_lbl = QLabel()
        self._rotation_row = QWidget()
        rot_l = QHBoxLayout(self._rotation_row)
        rot_l.setContentsMargins(0, 0, 0, 0)
        rot_l.setSpacing(4)
        self.rotation_spin = QDoubleSpinBox()
        self.rotation_spin.setRange(-180.0, 180.0)
        self.rotation_spin.setDecimals(1)
        self.rotation_spin.setSingleStep(5.0)
        self.rotation_spin.setValue(0.0)
        self.rotation_spin.setSuffix("°")
        _configure_compact_spin(self.rotation_spin)
        self.rotation_reset_btn = QToolButton()
        self.rotation_reset_btn.setText("0°")
        self.rotation_reset_btn.setProperty("compactIcon", True)
        self.rotation_reset_btn.setFixedSize(30, 26)
        rot_l.addWidget(self.rotation_spin, stretch=1)
        rot_l.addWidget(self.rotation_reset_btn)
        self._form.addRow(self._rotation_lbl, self._rotation_row)

        self.leader_cb = QCheckBox()
        self.leader_cb.setChecked(True)
        self.leader_cb.setStyleSheet("QCheckBox { background-color: transparent; }")
        self._form.addRow(self.leader_cb)

        self.show_value_cb = QCheckBox()
        self.show_value_cb.setChecked(True)
        self.show_value_cb.setStyleSheet("QCheckBox { background-color: transparent; }")
        self._form.addRow(self.show_value_cb)

        self.reset_pos_btn = QPushButton()
        self.reset_pos_btn.setMinimumWidth(0)
        self.reset_pos_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._form.addRow(self.reset_pos_btn)

        # Connections
        self.shape_combo.currentIndexChanged.connect(self._on_control_changed)
        self.opacity_spin.valueChanged.connect(self._on_control_changed)
        self.bg_cb.toggled.connect(self._on_control_changed)
        self.bg_color_btn.clicked.connect(self._on_pick_bg_color)
        self.bg_opacity_spin.valueChanged.connect(self._on_control_changed)
        self.border_style_combo.currentIndexChanged.connect(self._on_control_changed)
        self.border_width_spin.valueChanged.connect(self._on_control_changed)
        self.border_color_btn.clicked.connect(self._on_pick_border_color)
        self.border_color_reset_btn.clicked.connect(lambda: self.set_border_color(None))
        self.text_color_btn.clicked.connect(self._on_pick_text_color)
        self.text_color_reset_btn.clicked.connect(lambda: self.set_text_color(None))
        self.font_size_spin.valueChanged.connect(self._on_control_changed)
        self.bold_btn.toggled.connect(self._on_control_changed)
        self.italic_btn.toggled.connect(self._on_control_changed)
        self.align_cb.toggled.connect(self._on_control_changed)
        self.rotation_spin.valueChanged.connect(self._on_control_changed)
        self.rotation_reset_btn.clicked.connect(lambda: self.rotation_spin.setValue(0.0))
        self.leader_cb.toggled.connect(self._on_control_changed)
        self.show_value_cb.toggled.connect(self._on_control_changed)
        self.reset_pos_btn.clicked.connect(self.reset_position_requested.emit)

        self.set_mode(mode)
        self.retranslate_ui(lang)
        self.load_style(self._style, line_color=self._line_color)

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    def set_mode(self, mode: str) -> None:
        """Switch displayed fields between ``measurement``, ``line_caption``, and ``text_box``."""
        self._mode = mode
        is_full = mode in ("measurement", "line_caption")
        is_meas = mode == "measurement"
        _set_form_row_visible(self._form, self.shape_combo, True, self._shape_lbl)
        _set_form_row_visible(self._form, self.opacity_spin, is_full, self._opacity_lbl)
        _set_form_row_visible(self._form, self.bg_color_btn, is_full, self.bg_cb)
        _set_form_row_visible(self._form, self.bg_opacity_spin, is_full, self._bg_opacity_lbl)
        _set_form_row_visible(
            self._form, self.border_style_combo, True, self._border_style_lbl
        )
        _set_form_row_visible(
            self._form, self.border_width_spin, is_full, self._border_width_lbl
        )
        _set_form_row_visible(
            self._form, self._border_color_row, True, self._border_color_lbl
        )
        _set_form_row_visible(
            self._form, self._text_color_row, is_full, self._text_color_lbl
        )
        _set_form_row_visible(self._form, self._font_row, is_full, self._font_lbl)
        _set_form_row_visible(self._form, self.align_cb, is_full)
        _set_form_row_visible(
            self._form, self._rotation_row, is_full, self._rotation_lbl
        )
        _set_form_row_visible(self._form, self.leader_cb, is_full)
        _set_form_row_visible(self._form, self.show_value_cb, is_meas)
        _set_form_row_visible(self._form, self.reset_pos_btn, is_full)
        self.setTitle(
            self._t(
                "viewer_label_box_style_group"
                if mode == "text_box"
                else "viewer_label_style_group"
            )
        )

    def retranslate_ui(self, lang: str) -> None:
        self._lang = lang
        self.setTitle(
            self._t(
                "viewer_label_box_style_group"
                if self._mode == "text_box"
                else "viewer_label_style_group"
            )
        )
        self._shape_lbl.setText(self._t("viewer_label_shape"))
        for i, (_shape, key) in enumerate(_LABEL_SHAPE_I18N):
            if i < self.shape_combo.count():
                self.shape_combo.setItemText(i, self._t(key))
        self._opacity_lbl.setText(self._t("viewer_label_opacity"))
        self.bg_cb.setText(self._t("viewer_label_bg_toggle"))
        self._bg_opacity_lbl.setText(self._t("viewer_label_bg_opacity"))
        self._border_style_lbl.setText(self._t("viewer_label_border_style"))
        for i, (_bstyle, key) in enumerate(_LABEL_BORDER_I18N):
            if i < self.border_style_combo.count():
                self.border_style_combo.setItemText(i, self._t(key))
        self._border_width_lbl.setText(self._t("viewer_label_border_width"))
        self._border_color_lbl.setText(self._t("viewer_label_border_color"))
        self._text_color_lbl.setText(self._t("viewer_label_text_color"))
        reset_tip = self._t("viewer_label_reset_color_tip")
        self.border_color_reset_btn.setToolTip(reset_tip)
        self.text_color_reset_btn.setToolTip(reset_tip)
        self._font_lbl.setText(self._t("viewer_label_font"))
        self.bold_btn.setToolTip(self._t("viewer_label_bold_tip"))
        self.italic_btn.setToolTip(self._t("viewer_label_italic_tip"))
        self.align_cb.setText(self._t("viewer_label_align_with_line"))
        self._rotation_lbl.setText(self._t("viewer_label_rotation"))
        self.rotation_reset_btn.setToolTip(self._t("viewer_label_reset_rot_tip"))
        self.leader_cb.setText(self._t("viewer_label_show_leader"))
        self.show_value_cb.setText(self._t("viewer_label_show_value"))
        self.reset_pos_btn.setText(self._t("viewer_label_reset_pos"))
        self.reset_pos_btn.setToolTip(self._t("viewer_label_reset_pos_tip"))
        self._refresh_swatch_buttons()

    def set_line_color(self, line_color: tuple[float, float, float]) -> None:
        self._line_color = line_color
        self._refresh_swatch_buttons()

    def load_style(
        self,
        style: LabelStyle,
        *,
        line_color: tuple[float, float, float],
    ) -> None:
        self._syncing = True
        try:
            self._style = style
            self._line_color = line_color
            s_idx = self.shape_combo.findData(style.shape)
            if s_idx >= 0:
                self.shape_combo.setCurrentIndex(s_idx)
            self.opacity_spin.setValue(max(5, min(100, round(style.opacity * 100))))
            self.bg_cb.setChecked(style.bg_enabled)
            self.bg_opacity_spin.setValue(max(0, min(100, round(style.bg_opacity * 100))))
            b_idx = self.border_style_combo.findData(style.border_style)
            if b_idx >= 0:
                self.border_style_combo.setCurrentIndex(b_idx)
            self.border_width_spin.setValue(
                max(0.5, min(6.0, float(style.border_width)))
            )
            self.font_size_spin.setValue(max(6.0, min(36.0, float(style.font_size))))
            self.bold_btn.setChecked(style.bold)
            self.italic_btn.setChecked(style.italic)
            self.align_cb.setChecked(style.align_with_line)
            self.rotation_spin.setValue(max(-180.0, min(180.0, float(style.rotation))))
            self.leader_cb.setChecked(style.show_leader)
            self.show_value_cb.setChecked(style.show_value)
            self._refresh_swatch_buttons()
            self._refresh_enabled_states()
        finally:
            self._syncing = False

    def current_style(self) -> LabelStyle:
        shape = _coerce_enum(self.shape_combo.currentData(), LabelShape, self._style.shape)
        bstyle = _coerce_enum(
            self.border_style_combo.currentData(),
            LabelBorderStyle,
            self._style.border_style,
        )
        return replace(
            self._style,
            shape=shape,
            opacity=self.opacity_spin.value() / 100.0,
            bg_enabled=self.bg_cb.isChecked(),
            bg_opacity=self.bg_opacity_spin.value() / 100.0,
            border_style=bstyle,
            border_width=float(self.border_width_spin.value()),
            font_size=float(self.font_size_spin.value()),
            bold=self.bold_btn.isChecked(),
            italic=self.italic_btn.isChecked(),
            align_with_line=self.align_cb.isChecked(),
            rotation=float(self.rotation_spin.value()),
            show_leader=self.leader_cb.isChecked(),
            show_value=self.show_value_cb.isChecked(),
        )

    def set_bg_color(self, rgb: tuple[float, float, float]) -> None:
        self._style = replace(self._style, bg_color=rgb, bg_enabled=True)
        self._syncing = True
        try:
            self.bg_cb.setChecked(True)
            self._refresh_swatch_buttons()
            self._refresh_enabled_states()
        finally:
            self._syncing = False
        self.style_changed.emit(self.current_style())

    def set_border_color(self, rgb: tuple[float, float, float] | None) -> None:
        self._style = replace(self._style, border_color=rgb)
        self._refresh_swatch_buttons()
        self._refresh_enabled_states()
        self.style_changed.emit(self.current_style())

    def set_text_color(self, rgb: tuple[float, float, float] | None) -> None:
        self._style = replace(self._style, text_color=rgb)
        self._refresh_swatch_buttons()
        self._refresh_enabled_states()
        self.style_changed.emit(self.current_style())

    def _refresh_swatch_buttons(self) -> None:
        if self.bg_cb.isChecked():
            _style_swatch_button(self.bg_color_btn, self._style.bg_color)
        else:
            _style_swatch_button(
                self.bg_color_btn,
                self._style.bg_color,
                text_override=self._t("viewer_label_no_bg"),
                disabled_no_bg=True,
            )
        if self._style.border_color is None:
            _style_swatch_button(
                self.border_color_btn,
                self._line_color,
                text_override=self._t("viewer_label_color_auto"),
            )
        else:
            _style_swatch_button(self.border_color_btn, self._style.border_color)
        if self._style.text_color is None:
            _style_swatch_button(
                self.text_color_btn,
                self._line_color,
                text_override=self._t("viewer_label_color_auto"),
            )
        else:
            _style_swatch_button(self.text_color_btn, self._style.text_color)

    def _refresh_enabled_states(self) -> None:
        bg_on = self.bg_cb.isChecked()
        self.bg_color_btn.setEnabled(bg_on)
        self.bg_opacity_spin.setEnabled(bg_on)
        bstyle = _coerce_enum(
            self.border_style_combo.currentData(),
            LabelBorderStyle,
            self._style.border_style,
        )
        has_border = bstyle is not LabelBorderStyle.NONE
        self.border_width_spin.setEnabled(has_border)
        self.border_color_btn.setEnabled(has_border)
        self.border_color_reset_btn.setEnabled(
            has_border and self._style.border_color is not None
        )
        self.text_color_reset_btn.setEnabled(self._style.text_color is not None)
        self.rotation_reset_btn.setEnabled(abs(self.rotation_spin.value()) > 1e-6)

    def _on_control_changed(self, *_args: object) -> None:
        if self._syncing:
            return
        self._style = self.current_style()
        self._refresh_swatch_buttons()
        self._refresh_enabled_states()
        self.style_changed.emit(self._style)

    def _on_pick_bg_color(self) -> None:
        show_color_menu_with_recents(
            self.bg_color_btn,
            self._style.bg_color,
            self._prefs,
            self._lang,
            self.set_bg_color,
        )

    def _on_pick_border_color(self) -> None:
        cur = self._style.border_color or self._line_color
        show_color_menu_with_recents(
            self.border_color_btn,
            cur,
            self._prefs,
            self._lang,
            self.set_border_color,
        )

    def _on_pick_text_color(self) -> None:
        cur = self._style.text_color or self._line_color
        show_color_menu_with_recents(
            self.text_color_btn,
            cur,
            self._prefs,
            self._lang,
            self.set_text_color,
        )


def _coerce_enum[EnumT: Enum](value: object, enum_cls: type[EnumT], fallback: EnumT) -> EnumT:
    """Safely convert PySide6 ``itemData()`` (which may yield ``str`` for ``StrEnum``)."""
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError:
            return fallback
    return fallback


class _RichAnnotTextEdit(QTextEdit):
    """QTextEdit exposing QLineEdit-compatible ``text()``, ``setText()`` and ``textEdited``."""

    textEdited = Signal(str)  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptRichText(True)
        self.textChanged.connect(lambda: self.textEdited.emit(self.toPlainText()))

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, value: str) -> None:  # noqa: N802
        self.setPlainText(value)


class _DockTitleBar(QWidget):
    """Custom crisp dock title bar with large 24x24 Float/Dock and Close buttons."""

    def __init__(
        self, dock: QDockWidget, *, dark: bool = False, lang: str = DEFAULT_LANGUAGE
    ) -> None:
        super().__init__(dock)
        self._dock = dock
        self.setObjectName("dockTitleBar")
        self.setFixedHeight(32)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 6, 3)
        layout.setSpacing(4)

        self._title_lbl = QLabel(dock.windowTitle(), self)
        self._title_lbl.setObjectName("dockTitleLabel")
        self._title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._title_lbl, stretch=1)

        self._float_btn = QToolButton(self)
        self._float_btn.setProperty("compactIcon", True)
        self._float_btn.setProperty("dockTitleBtn", True)
        self._float_btn.setFixedSize(24, 24)
        self._float_btn.setIconSize(QSize(14, 14))
        self._float_btn.setAutoRaise(True)
        self._float_btn.clicked.connect(lambda: dock.setFloating(not dock.isFloating()))
        layout.addWidget(self._float_btn)

        self._close_btn = QToolButton(self)
        self._close_btn.setProperty("compactIcon", True)
        self._close_btn.setProperty("dockTitleBtn", True)
        self._close_btn.setProperty("dockCloseBtn", True)
        self._close_btn.setFixedSize(24, 24)
        self._close_btn.setIconSize(QSize(14, 14))
        self._close_btn.setAutoRaise(True)
        self._close_btn.clicked.connect(dock.close)
        layout.addWidget(self._close_btn)

        dock.windowTitleChanged.connect(self._title_lbl.setText)
        self.set_theme(dark)
        self.retranslate_ui(lang)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dock.setFloating(not self._dock.isFloating())
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def set_theme(self, dark: bool) -> None:
        self._float_btn.setIcon(get_icon("dock_float", dark=dark, size=14))
        self._close_btn.setIcon(get_icon("dock_close", dark=dark, size=14))

    def retranslate_ui(self, lang: str) -> None:
        self._float_btn.setToolTip(tr("viewer_float_panel", lang))
        self._close_btn.setToolTip(tr("viewer_close_panel", lang))


class _SmartDockWidget(QDockWidget):
    """QDockWidget that centers its title-bar drag anchor on the cursor when dragging."""

    def __init__(self, preferred_float_size: QSize, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._preferred_float_size = preferred_float_size
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            event.button() == Qt.MouseButton.LeftButton
            and not self.isFloating()
            and event.position().y() <= 34.0
            and event.position().x() < max(40.0, self.width() - 56.0)
        ):
            centered_local = QPointF(
                self._preferred_float_size.width() * 0.5,
                min(max(event.position().y(), 4.0), 16.0),
            )
            centered = QMouseEvent(
                event.type(),
                centered_local,
                event.globalPosition(),
                event.button(),
                event.buttons(),
                event.modifiers(),
            )
            super().mousePressEvent(centered)
            return
        super().mousePressEvent(event)


def _stamp_display_label(spec: StampSpec, lang: str) -> str:
    if spec.kind is StampKind.PRESET and spec.preset is not None:
        return get_preset_stamp_text(spec.preset, lang)
    if spec.kind is StampKind.TEXT and spec.text is not None:
        return spec.text.strip()
    if spec.kind is StampKind.IMAGE and spec.image_path is not None:
        return spec.image_path.name
    return "Stamp"


class _SessionSnapshotCommand(QUndoCommand):
    """Lightweight Undo/Redo command restoring before/after :class:`SessionSnapshot`."""

    def __init__(
        self,
        tab: PdfViewerTab,
        before: SessionSnapshot,
        after: SessionSnapshot,
        description: str,
    ) -> None:
        super().__init__(description)
        self._tab = tab
        self._before = before
        self._after = after
        self._first_redo = True

    def undo(self) -> None:
        self._tab._apply_snapshot(self._before)

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
            return
        self._tab._apply_snapshot(self._after)


def _make_separator() -> QFrame:
    sep = QFrame()
    sep.setFrameShape(QFrame.Shape.VLine)
    sep.setProperty("separator", True)
    return sep


@dataclass
class _DocTabState:
    """Isolated editing state for one open PDF document tab."""

    session: DocumentSession
    undo_stack: QUndoStack
    current_page_index: int = 0
    zoom_factor: float = 1.0
    editing_target: tuple[str, int] | None = None


class PdfViewerTab(QWidget):
    """Tab widget combining tiled PDF viewer, dockable panels, Undo/Redo, and M5 tools."""

    send_to_tool_requested = Signal(str, Path)
    document_opened = Signal(Path)
    fullscreen_requested = Signal()
    shortcuts_requested = Signal()
    open_backstage_requested = Signal()
    session_state_changed = Signal()
    undo_redo_state_changed = Signal(bool, bool)

    def __init__(
        self,
        lang: str = DEFAULT_LANGUAGE,
        *,
        on_result: Callable[[OperationResult], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        preferences: AppPreferences | None = None,
        custom_shapes: CustomShapeLibrary | None = None,
        show_internal_ribbon: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._on_result = on_result
        self._on_error = on_error
        self._prefs = preferences
        self._shape_library = custom_shapes if custom_shapes is not None else CustomShapeLibrary()
        self._stamp_library = CustomStampLibrary()
        self._show_internal_ribbon = show_internal_ribbon
        self._dark_theme: bool = False
        self._thread_pool = QThreadPool.globalInstance()
        self._active_worker: CoreTaskWorker | None = None

        self._doc_tabs: list[_DocTabState] = [
            _DocTabState(session=DocumentSession(), undo_stack=QUndoStack(self))
        ]
        self._active_doc_idx: int = 0
        self._session = self._doc_tabs[0].session
        self._undo_stack = self._doc_tabs[0].undo_stack
        self._wire_undo_stack(self._undo_stack)
        self._current_page_index: int = 0
        self._tile_cache = PdfTileCache()
        self._syncing_doc_tabs: bool = False

        self._editing_target: tuple[str, int] | None = None
        self._experimental_native_enabled: bool = False
        self._native_text_mode: bool = False
        self._native_objects_mode: bool = False
        self._selected_native_obj: NativePdfObject | None = None
        self._detected_native_objs: list[NativePdfObject] = []
        self._last_native_clip_rect: tuple[float, float, float, float] | None = None
        self._quick_mode_buttons: dict[ViewerMode, QToolButton] = {}
        self._synced_mode_buttons: dict[ViewerMode, list[QToolButton]] = {}
        self._synced_action_buttons: list[tuple[QToolButton, str, str]] = []
        self._synced_zoom_combos: list[QComboBox] = []
        self._ribbon_groups: list[tuple[RibbonGroup, str]] = []
        self._syncing_controls: bool = False
        self._syncing_docks: bool = False
        self._drag_before_snapshot: SessionSnapshot | None = None
        self._internal_clipboard: list[tuple[str, object]] = []
        self._paste_cascade: int = 0
        self._copied_style: _CopiedVisualStyle | None = None
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_system_clipboard_changed)

        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._build_ui()
        if self._prefs is not None:
            saved_styles = self._prefs.get_tool_styles()
            if saved_styles:
                self._canvas.set_tool_styles(saved_styles)
        self._connect_signals()
        self.retranslate_ui(self._lang)
        self._update_doc_controls()
        self._update_stamp_kind_ui()
        self._update_edit_mode_ui()
        self._refresh_icons()

    def _wire_undo_stack(self, stack: QUndoStack) -> None:
        stack.canUndoChanged.connect(
            lambda _v, s=stack: self._on_undo_stack_state_changed(s)
        )
        stack.canRedoChanged.connect(
            lambda _v, s=stack: self._on_undo_stack_state_changed(s)
        )

    def _on_undo_stack_state_changed(self, stack: QUndoStack) -> None:
        if stack is not self._undo_stack:
            return
        can_u = stack.canUndo()
        can_r = stack.canRedo()
        if hasattr(self, "_undo_btn"):
            self._set_enabled_with_reason(
                self._undo_btn,
                can_u,
                f"{self._t('viewer_undo')} (Ctrl+Z)",
                "reason_nothing_to_undo",
            )
            self._set_enabled_with_reason(
                self._redo_btn,
                can_r,
                f"{self._t('viewer_redo')} (Ctrl+Y)",
                "reason_nothing_to_redo",
            )
        self.undo_redo_state_changed.emit(can_u, can_r)

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    def _push_snapshot(self, before: SessionSnapshot, desc: str) -> None:
        after = self._session.capture_snapshot()
        self._undo_stack.push(_SessionSnapshotCommand(self, before, after, desc))

    def _apply_snapshot(self, snapshot: SessionSnapshot) -> None:
        prev_pages = self._session.pages
        prev_bookmarks = self._session.bookmarks
        prev_uid = self._current_page_uid() if self._session.page_count > 0 else -1
        prev_paint = self._session.get_paint_layer(prev_uid) if prev_uid >= 0 else None

        self._session.restore_snapshot(snapshot)
        if self._session.page_count > 0:
            self._current_page_index = min(self._current_page_index, self._session.page_count - 1)
        else:
            self._current_page_index = 0
        self._editing_target = None
        self._sync_scale_controls(self._session.default_calibration)
        self._canvas.set_calibration(self._session.default_calibration)
        self._canvas.set_unit(self._session.unit)

        new_uid = self._current_page_uid() if self._session.page_count > 0 else -1
        pages_changed = snapshot.pages != prev_pages
        if pages_changed:
            self._refresh_thumbnails()
        if snapshot.bookmarks != prev_bookmarks:
            self._refresh_bookmarks_list()

        # Instant Undo/Redo: reuse existing TiledPageItem when only overlays/paint changed!
        if pages_changed or new_uid != prev_uid or self._canvas.page_item is None:
            self._load_current_page()
        else:
            new_strokes = self._session.get_paint_strokes(new_uid)
            new_paint = self._session.get_paint_layer(new_uid)
            if new_strokes != self._canvas.get_paint_strokes() or new_paint != prev_paint:
                self._canvas.load_paint_strokes(new_strokes, legacy_png=new_paint)
            self._reload_current_page_overlays()

        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _set_enabled_with_reason(
        self,
        target: object,
        enabled: bool,
        base_tip: str,
        reason_key: str,
    ) -> None:
        setter = getattr(target, "setEnabled", None)
        tip_setter = getattr(target, "setToolTip", None)
        if callable(setter):
            setter(bool(enabled))
        if callable(tip_setter):
            if enabled:
                tip_setter(base_tip)
            else:
                reason = self._t(reason_key)
                tip_setter(f"{base_tip}\n({self._t('disabled_reason_prefix')}: {reason})")

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _make_mode_btn(self, mode: ViewerMode) -> QToolButton:
        btn = QToolButton()
        btn.setCheckable(True)
        btn.setIconSize(QSize(18, 18))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._mode_group.addButton(btn)
        self._mode_buttons[mode] = btn
        return btn

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)

        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_buttons: dict[ViewerMode, QToolButton] = {}

        def _reg_group(title_key: str, *, sep: bool = True) -> RibbonGroup:
            grp = RibbonGroup(show_separator=sep)
            self._ribbon_groups.append((grp, title_key))
            return grp

        def _make_quick_mode_btn(mode: ViewerMode, *, large: bool = False) -> QToolButton:
            btn = QToolButton()
            btn.setCheckable(True)
            if large:
                configure_large_ribbon_button(btn, icon_size=24)
            else:
                configure_compact_ribbon_button(btn, icon_size=15)
            self._quick_mode_buttons[mode] = btn
            btn.clicked.connect(lambda checked, m=mode: self.set_mode(m) if checked else None)
            return btn

        # Legacy utility buttons kept synced with MainWindow QAT / Backstage / tests
        self._open_btn = QToolButton()
        self._open_btn.setIconSize(QSize(18, 18))
        self._recent_btn = QToolButton()
        self._recent_btn.setIconSize(QSize(18, 18))
        self._recent_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._recent_menu = QMenu(self._recent_btn)
        self._recent_btn.setMenu(self._recent_menu)
        self._save_btn = QToolButton()
        self._save_btn.setIconSize(QSize(18, 18))
        self._flatten_save_cb = QCheckBox()
        self._undo_btn = QToolButton()
        self._undo_btn.setEnabled(False)
        self._redo_btn = QToolButton()
        self._redo_btn.setEnabled(False)
        self._send_to_btn = QToolButton()
        self._send_to_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._send_to_menu = QMenu(self._send_to_btn)
        self._send_to_btn.setMenu(self._send_to_menu)
        self._send_to_btn.setEnabled(False)

        def _make_compact_tools_group() -> RibbonGroup:
            grp = _reg_group("grp_tools")
            grid = QGridLayout()
            grid.setSpacing(1)
            pan_b = QToolButton()
            pan_b.setCheckable(True)
            configure_compact_ribbon_button(pan_b, icon_size=14)
            pan_b.clicked.connect(
                lambda checked: self.set_mode(ViewerMode.PAN) if checked else None
            )
            self._synced_mode_buttons.setdefault(ViewerMode.PAN, []).append(pan_b)

            sel_b = QToolButton()
            sel_b.setCheckable(True)
            sel_b.setChecked(True)
            configure_compact_ribbon_button(sel_b, icon_size=14)
            sel_b.clicked.connect(
                lambda checked: self.set_mode(ViewerMode.SELECT) if checked else None
            )
            self._synced_mode_buttons.setdefault(ViewerMode.SELECT, []).append(sel_b)

            copy_b = configure_compact_ribbon_button(QToolButton(), icon_size=14)
            copy_b.clicked.connect(self.copy_selected)
            paste_b = configure_compact_ribbon_button(QToolButton(), icon_size=14)
            paste_b.clicked.connect(self.paste_from_clipboard)
            dup_b = configure_compact_ribbon_button(QToolButton(), icon_size=14)
            dup_b.clicked.connect(self.duplicate_selected)
            del_b = configure_compact_ribbon_button(QToolButton(), icon_size=14)
            del_b.clicked.connect(self._on_delete_selected_overlay)

            self._synced_action_buttons.extend(
                [
                    (copy_b, "copy", "viewer_copy"),
                    (paste_b, "paste", "viewer_paste"),
                    (dup_b, "duplicate", "viewer_duplicate"),
                    (del_b, "trash", "viewer_delete_short"),
                ]
            )
            grid.addWidget(pan_b, 0, 0)
            grid.addWidget(paste_b, 0, 1)
            grid.addWidget(sel_b, 1, 0)
            grid.addWidget(dup_b, 1, 1)
            grid.addWidget(copy_b, 2, 0)
            grid.addWidget(del_b, 2, 1)
            grp.set_content_layout(grid)
            return grp

        def _make_compact_view_group(*, include_panel_toggles: bool = False) -> RibbonGroup:
            grp = _reg_group("grp_view")
            vl = QVBoxLayout()
            vl.setSpacing(2)
            zrow = QHBoxLayout()
            zrow.setSpacing(2)
            z_out = QToolButton()
            z_out.setProperty("compactIcon", True)
            z_out.setIconSize(QSize(18, 18))
            z_out.setFixedSize(28, 28)
            z_out.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            z_out.clicked.connect(lambda: self._canvas.zoom_out())
            z_combo = QComboBox()
            z_combo.setEditable(True)
            z_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            z_combo.setMinimumWidth(88)
            z_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            for pct in (10, 25, 50, 75, 100, 150, 200, 400, 800, 1600, 3200, 6400):
                z_combo.addItem(f"{pct}%", pct / 100.0)
            z_combo.setCurrentIndex(4)
            z_combo.currentIndexChanged.connect(
                lambda _i, c=z_combo: self._on_synced_zoom_combo_changed(c)
            )
            line_edit = z_combo.lineEdit()
            if line_edit is not None:
                line_edit.returnPressed.connect(
                    lambda c=z_combo: self._on_zoom_combo_text_entered(c)
                )
            self._synced_zoom_combos.append(z_combo)
            z_in = QToolButton()
            z_in.setProperty("compactIcon", True)
            z_in.setIconSize(QSize(18, 18))
            z_in.setFixedSize(28, 28)
            z_in.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            z_in.clicked.connect(lambda: self._canvas.zoom_in())
            zrow.addWidget(z_out)
            zrow.addWidget(z_combo, stretch=1)
            zrow.addWidget(z_in)
            vl.addLayout(zrow)

            irow = QHBoxLayout()
            irow.setSpacing(2)
            z_100 = QToolButton()
            z_100.clicked.connect(lambda: self._canvas.set_zoom(1.0))
            fw = QToolButton()
            fw.clicked.connect(lambda: self._canvas.fit_width())
            fp = QToolButton()
            fp.clicked.connect(lambda: self._canvas.fit_page())
            rl = QToolButton()
            rl.clicked.connect(lambda: self._on_thumb_rotate(self._current_page_index, -90))
            rr = QToolButton()
            rr.clicked.connect(lambda: self._on_thumb_rotate(self._current_page_index, 90))
            for b, ic, tk in (
                (z_out, "zoom_out", "view_zoom_out"),
                (z_in, "zoom_in", "view_zoom_in"),
                (z_100, "zoom_100", "view_zoom_100"),
                (fw, "fit_width", "viewer_fit_width"),
                (fp, "fit_page", "viewer_fit_page"),
                (rl, "rotate_left", "view_rotate_left"),
                (rr, "rotate_right", "view_rotate_right"),
            ):
                self._synced_action_buttons.append((b, ic, tk))
            for b in (z_100, fw, fp, rl, rr):
                b.setProperty("compactIcon", True)
                b.setIconSize(QSize(18, 18))
                b.setFixedSize(28, 28)
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                irow.addWidget(b)
            if include_panel_toggles:
                irow.addWidget(self._toggle_thumbs_btn)
                irow.addWidget(self._toggle_props_btn)
            vl.addLayout(irow)
            grp.set_content_layout(vl)
            return grp

        # Shared primary mode buttons (Główne compact 3-row group)
        self._toggle_thumbs_btn = QToolButton()
        self._toggle_thumbs_btn.setProperty("compactIcon", True)
        self._toggle_thumbs_btn.setIconSize(QSize(18, 18))
        self._toggle_thumbs_btn.setFixedSize(28, 28)
        self._toggle_thumbs_btn.setCheckable(True)
        self._toggle_thumbs_btn.setChecked(True)
        self._toggle_thumbs_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._toggle_props_btn = QToolButton()
        self._toggle_props_btn.setProperty("compactIcon", True)
        self._toggle_props_btn.setIconSize(QSize(18, 18))
        self._toggle_props_btn.setFixedSize(28, 28)
        self._toggle_props_btn.setCheckable(True)
        self._toggle_props_btn.setChecked(False)
        self._toggle_props_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        # ---------------- Ribbon Page 0: Główne ----------------
        self._ribbon_home = QWidget()
        home_l = QHBoxLayout(self._ribbon_home)
        home_l.setContentsMargins(4, 2, 4, 2)
        home_l.setSpacing(0)

        home_tools_grp = _make_compact_tools_group()
        self._pan_btn = self._synced_mode_buttons[ViewerMode.PAN][0]
        self._select_btn = self._synced_mode_buttons[ViewerMode.SELECT][0]
        self._mode_buttons[ViewerMode.PAN] = self._pan_btn
        self._mode_buttons[ViewerMode.SELECT] = self._select_btn
        self._mode_group.addButton(self._pan_btn)
        self._mode_group.addButton(self._select_btn)
        self._copy_btn = QToolButton()
        self._paste_btn = QToolButton()
        self._dup_btn = QToolButton()
        self._dup_btn.setEnabled(False)
        home_l.addWidget(home_tools_grp)

        home_view_grp = _make_compact_view_group(include_panel_toggles=True)
        self._home_zoom_combo = self._synced_zoom_combos[0]
        self._zoom_out_btn = QToolButton()
        self._zoom_in_btn = QToolButton()
        self._home_zoom_100_btn = QToolButton()
        self._fit_width_btn = QToolButton()
        self._fit_page_btn = QToolButton()
        self._home_rot_l_btn = QToolButton()
        self._home_rot_r_btn = QToolButton()
        home_l.addWidget(home_view_grp)

        # Group 3: Zawartość (Beta - experimental native PDF editing)
        g_content = _reg_group("grp_content_beta")
        g_content_l = QHBoxLayout()
        g_content_l.setSpacing(3)
        self._native_text_btn = QToolButton()
        self._native_text_btn.setCheckable(True)
        configure_large_ribbon_button(self._native_text_btn, icon_size=24)
        self._native_objects_btn = QToolButton()
        self._native_objects_btn.setCheckable(True)
        configure_large_ribbon_button(self._native_objects_btn, icon_size=24)
        g_content_l.addWidget(self._native_text_btn)
        g_content_l.addWidget(self._native_objects_btn)
        g_content.set_content_layout(g_content_l)
        home_l.addWidget(g_content)

        # Group 4: Komentarze (quick access matching Screenshot 2)
        g_hcomm = _reg_group("grp_comments", sep=False)
        g_hcomm_l = QHBoxLayout()
        g_hcomm_l.setSpacing(4)
        hc_col1 = QVBoxLayout()
        hc_col1.setSpacing(1)
        hc_col1.addWidget(_make_quick_mode_btn(ViewerMode.TYPEWRITER))
        hc_col1.addWidget(_make_quick_mode_btn(ViewerMode.HIGHLIGHT))
        hc_col1.addWidget(_make_quick_mode_btn(ViewerMode.UNDERLINE))
        hc_col2 = QVBoxLayout()
        hc_col2.setSpacing(1)
        hc_col2.addWidget(_make_quick_mode_btn(ViewerMode.NOTE))
        hc_col2.addWidget(_make_quick_mode_btn(ViewerMode.ARROW))
        hc_col2.addWidget(_make_quick_mode_btn(ViewerMode.LINE))
        g_hcomm_l.addLayout(hc_col1)
        g_hcomm_l.addLayout(hc_col2)
        quick_stamp_btn = _make_quick_mode_btn(ViewerMode.STAMP, large=True)
        self._quick_stamp_btn = quick_stamp_btn
        self._stamp_menu = QMenu(self)
        self._stamp_menu.setToolTipsVisible(True)
        self._stamp_menu.aboutToShow.connect(self._rebuild_stamp_menu)
        quick_stamp_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        quick_stamp_btn.setMinimumWidth(78)
        quick_stamp_btn.setMenu(self._stamp_menu)
        g_hcomm_l.addWidget(quick_stamp_btn)
        g_hcomm.set_content_layout(g_hcomm_l)
        home_l.addWidget(g_hcomm)
        home_l.addStretch(1)

        # ---------------- Ribbon Page 3: Widok (View tab) ----------------
        self._ribbon_view = QWidget()
        view_l = QHBoxLayout(self._ribbon_view)
        view_l.setContentsMargins(4, 2, 4, 2)
        view_l.setSpacing(0)
        view_l.addWidget(_make_compact_tools_group())

        gv_zoom = _reg_group("grp_zoom")
        gv_zoom_l = QHBoxLayout()
        gv_zoom_l.setSpacing(2)
        self._v_zoom_in_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_zoom_out_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_zoom_100_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_fit_w_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_fit_p_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        for b in (
            self._v_zoom_in_btn,
            self._v_zoom_out_btn,
            self._v_zoom_100_btn,
            self._v_fit_w_btn,
            self._v_fit_p_btn,
        ):
            gv_zoom_l.addWidget(b)
        gv_zoom.set_content_layout(gv_zoom_l)
        view_l.addWidget(gv_zoom)

        gv_page = _reg_group("grp_page")
        gv_page_l = QHBoxLayout()
        gv_page_l.setSpacing(2)
        self._v_rot_l_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_rot_r_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        gv_page_l.addWidget(self._v_rot_l_btn)
        gv_page_l.addWidget(self._v_rot_r_btn)
        gv_page.set_content_layout(gv_page_l)
        view_l.addWidget(gv_page)

        gv_panels = _reg_group("grp_panels")
        gv_panels_l = QHBoxLayout()
        gv_panels_l.setSpacing(2)
        self._v_thumbs_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_thumbs_btn.setCheckable(True)
        self._v_thumbs_btn.setChecked(True)
        self._v_props_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_props_btn.setCheckable(True)
        self._v_props_btn.setChecked(False)
        self._v_objects_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_objects_btn.setCheckable(True)
        self._v_objects_btn.setChecked(False)
        self._v_bookmarks_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_statusbar_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._v_statusbar_btn.setCheckable(True)
        self._v_statusbar_btn.setChecked(True)
        self._reset_layout_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        for b in (
            self._v_thumbs_btn,
            self._v_props_btn,
            self._v_objects_btn,
            self._v_bookmarks_btn,
            self._v_statusbar_btn,
            self._reset_layout_btn,
        ):
            gv_panels_l.addWidget(b)
        gv_panels.set_content_layout(gv_panels_l)
        view_l.addWidget(gv_panels)

        gv_grid = _reg_group("grp_grid_appearance", sep=False)
        gv_grid_l = QHBoxLayout()
        gv_grid_l.setSpacing(3)
        self._grid_mode_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._grid_mode_btn.setCheckable(True)
        self._grid_mode_btn.setChecked(False)
        self._fullscreen_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._view_shortcuts_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        gv_grid_l.addWidget(self._grid_mode_btn)
        gv_grid_l.addWidget(self._fullscreen_btn)
        gv_grid_l.addWidget(self._view_shortcuts_btn)
        gv_grid.set_content_layout(gv_grid_l)
        view_l.addWidget(gv_grid)
        view_l.addStretch(1)

        # ---------------- Ribbon Page 1: Komentarze (grouped) ----------------
        self._ribbon_comment = QWidget()
        comm_l = QHBoxLayout(self._ribbon_comment)
        comm_l.setContentsMargins(4, 2, 4, 2)
        comm_l.setSpacing(0)
        comm_l.addWidget(_make_compact_tools_group())
        comm_l.addWidget(_make_compact_view_group())

        gc_text = _reg_group("grp_text_notes")
        gc_text_g = QGridLayout()
        gc_text_g.setSpacing(2)
        for idx, mode in enumerate(
            (ViewerMode.TEXT, ViewerMode.TYPEWRITER, ViewerMode.CALLOUT, ViewerMode.NOTE)
        ):
            btn = self._make_mode_btn(mode)
            btn.setProperty("compactIcon", True)
            btn.setFixedSize(28, 28)
            gc_text_g.addWidget(btn, idx // 2, idx % 2)
        gc_text.set_content_layout(gc_text_g)
        comm_l.addWidget(gc_text)

        gc_mark = _reg_group("grp_markup")
        gc_mark_g = QGridLayout()
        gc_mark_g.setSpacing(2)
        for idx, mode in enumerate(
            (ViewerMode.HIGHLIGHT, ViewerMode.UNDERLINE, ViewerMode.STRIKETHROUGH)
        ):
            btn = self._make_mode_btn(mode)
            btn.setProperty("compactIcon", True)
            btn.setFixedSize(28, 28)
            gc_mark_g.addWidget(btn, idx // 2, idx % 2)
        gc_mark.set_content_layout(gc_mark_g)
        comm_l.addWidget(gc_mark)

        gc_shape = _reg_group("grp_lines_shapes")
        gc_shape_g = QGridLayout()
        gc_shape_g.setSpacing(2)
        for idx, mode in enumerate(
            (
                ViewerMode.LINE,
                ViewerMode.ARROW,
                ViewerMode.POLYLINE_SHAPE,
                ViewerMode.POLYGON_FREE,
                ViewerMode.CLOUD,
            )
        ):
            btn = self._make_mode_btn(mode)
            btn.setProperty("compactIcon", True)
            btn.setFixedSize(28, 28)
            gc_shape_g.addWidget(btn, idx // 4, idx % 4)
        self._shapes_btn = QToolButton()
        self._shapes_btn.setProperty("compactIcon", True)
        self._shapes_btn.setIconSize(QSize(18, 18))
        self._shapes_btn.setFixedSize(34, 28)
        self._shapes_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._shapes_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._shapes_menu = QMenu(self._shapes_btn)
        self._shapes_btn.setMenu(self._shapes_menu)
        self._custom_shapes_btn = QToolButton()
        self._custom_shapes_btn.setProperty("compactIcon", True)
        self._custom_shapes_btn.setIconSize(QSize(18, 18))
        self._custom_shapes_btn.setFixedSize(34, 28)
        self._custom_shapes_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._custom_shapes_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._custom_shapes_menu = QMenu(self._custom_shapes_btn)
        self._custom_shapes_btn.setMenu(self._custom_shapes_menu)
        self._shape_dim_btn = QToolButton()
        self._shape_dim_btn.setProperty("compactIcon", True)
        self._shape_dim_btn.setIconSize(QSize(18, 18))
        self._shape_dim_btn.setFixedSize(28, 28)
        self._shape_dim_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        gc_shape_g.addWidget(self._shapes_btn, 1, 1)
        gc_shape_g.addWidget(self._custom_shapes_btn, 1, 2)
        gc_shape_g.addWidget(self._shape_dim_btn, 1, 3)
        gc_shape.set_content_layout(gc_shape_g)
        comm_l.addWidget(gc_shape)

        gc_paint = _reg_group("grp_drawing")
        gc_paint_outer = QHBoxLayout()
        gc_paint_outer.setSpacing(6)

        gc_paint_v = QVBoxLayout()
        gc_paint_v.setContentsMargins(0, 0, 0, 0)
        gc_paint_v.setSpacing(2)
        pb_r1 = QHBoxLayout()
        pb_r1.setContentsMargins(0, 0, 0, 0)
        pb_r1.setSpacing(2)
        for mode in (
            ViewerMode.PENCIL,
            ViewerMode.PEN,
            ViewerMode.FINELINER,
            ViewerMode.BRUSH,
            ViewerMode.CRAYON,
            ViewerMode.WATERCOLOR,
            ViewerMode.MARKER,
            ViewerMode.SPRAY,
            ViewerMode.ERASER,
        ):
            b_btn = self._make_mode_btn(mode)
            b_btn.setProperty("compactIcon", True)
            b_btn.setIconSize(QSize(18, 18))
            b_btn.setFixedSize(28, 28)
            pb_r1.addWidget(b_btn)
        pb_r1.addStretch(1)
        gc_paint_v.addLayout(pb_r1)

        pb_r2 = QHBoxLayout()
        pb_r2.setContentsMargins(0, 0, 0, 0)
        pb_r2.setSpacing(6)
        self._brush_dual_color = DualColorControl(
            preferences=self._prefs,
            lang=self._lang,
        )
        self._brush_color_btn = self._brush_dual_color._slot_btns[0]
        self._recent_colors_strip = RecentColorsStrip(
            preferences=self._prefs,
            lang=self._lang,
            swatch_count=4,
        )
        pb_r2.addWidget(self._brush_dual_color, alignment=Qt.AlignmentFlag.AlignVCenter)
        pb_r2.addWidget(self._recent_colors_strip, alignment=Qt.AlignmentFlag.AlignVCenter)
        pb_r2.addStretch(1)
        gc_paint_v.addLayout(pb_r2)

        # Clean 2-row right-aligned parameter grid so Grubość and Krycie stay glued to their spins
        params_grid = QGridLayout()
        params_grid.setContentsMargins(0, 0, 0, 0)
        params_grid.setHorizontalSpacing(4)
        params_grid.setVerticalSpacing(3)

        self._brush_size_lbl = QLabel()
        self._brush_size_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._brush_size_lbl.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._brush_size_spin = QDoubleSpinBox()
        self._brush_size_spin.setRange(0.2, 100.0)
        self._brush_size_spin.setDecimals(1)
        self._brush_size_spin.setSingleStep(0.5)
        self._brush_size_spin.setValue(2.0)
        self._brush_size_spin.setSuffix(" px")
        self._brush_size_spin.setFixedWidth(70)
        self._brush_size_spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._brush_opacity_lbl = QLabel()
        self._brush_opacity_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._brush_opacity_lbl.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._brush_opacity_spin = QSpinBox()
        self._brush_opacity_spin.setRange(5, 100)
        self._brush_opacity_spin.setValue(85)
        self._brush_opacity_spin.setSuffix("%")
        self._brush_opacity_spin.setFixedWidth(70)
        self._brush_opacity_spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        params_grid.addWidget(self._brush_size_lbl, 0, 0)
        params_grid.addWidget(self._brush_size_spin, 0, 1)
        params_grid.addWidget(self._brush_opacity_lbl, 1, 0)
        params_grid.addWidget(self._brush_opacity_spin, 1, 1)

        params_box = QWidget()
        params_box.setLayout(params_grid)

        gc_paint_outer.addLayout(gc_paint_v)
        gc_paint_outer.addWidget(params_box, alignment=Qt.AlignmentFlag.AlignVCenter)
        gc_paint.set_content_layout(gc_paint_outer)
        comm_l.addWidget(gc_paint)

        gc_st = _reg_group("grp_stamps_redact")
        gc_st_l = QHBoxLayout()
        gc_st_l.setSpacing(2)
        stamp_btn = self._make_mode_btn(ViewerMode.STAMP)
        self._stamp_ribbon_btn = stamp_btn
        configure_large_ribbon_button(stamp_btn, icon_size=22)
        stamp_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        stamp_btn.setMinimumWidth(78)
        stamp_btn.setMenu(self._stamp_menu)
        redact_btn = self._make_mode_btn(ViewerMode.REDACT)
        configure_large_ribbon_button(redact_btn, icon_size=22)
        redact_btn.setMinimumWidth(58)
        gc_st_l.addWidget(stamp_btn)
        gc_st_l.addWidget(redact_btn)
        gc_st.set_content_layout(gc_st_l)
        comm_l.addWidget(gc_st)

        gc_obj = _reg_group("grp_objects", sep=False)
        gc_obj_l = QHBoxLayout()
        gc_obj_l.setSpacing(2)
        self._flatten_item_comment_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        self._flatten_item_comment_btn.setMinimumWidth(104)
        gc_obj_l.addWidget(self._flatten_item_comment_btn)
        gc_obj.set_content_layout(gc_obj_l)
        comm_l.addWidget(gc_obj)
        comm_l.addStretch(1)

        # ---------------- Ribbon Page 2: Pomiary (grouped) ----------------
        self._ribbon_measure = QWidget()
        meas_l = QHBoxLayout(self._ribbon_measure)
        meas_l.setContentsMargins(4, 2, 4, 2)
        meas_l.setSpacing(0)
        meas_l.addWidget(_make_compact_tools_group())
        meas_l.addWidget(_make_compact_view_group())

        gm_tools = _reg_group("grp_measurements")
        gm_tools_l = QHBoxLayout()
        gm_tools_l.setSpacing(3)
        for mode in (
            ViewerMode.CALIBRATE,
            ViewerMode.DISTANCE,
            ViewerMode.POLYLINE,
            ViewerMode.AREA,
            ViewerMode.ANGLE,
        ):
            mb = self._make_mode_btn(mode)
            configure_large_ribbon_button(mb, icon_size=22)
            gm_tools_l.addWidget(mb)
        gm_tools.set_content_layout(gm_tools_l)
        meas_l.addWidget(gm_tools)

        gm_scale = _reg_group("grp_scale_units")
        gm_scale_g = QGridLayout()
        gm_scale_g.setSpacing(3)
        self._meas_ribbon_scale_lbl = QLabel()
        self._meas_ribbon_scale_combo = QComboBox()
        for ratio in _SCALE_PRESETS:
            self._meas_ribbon_scale_combo.addItem(f"1:{int(ratio)}", ratio)
        self._meas_ribbon_scale_combo.addItem("Custom", None)
        self._meas_ribbon_unit_lbl = QLabel()
        self._meas_ribbon_unit_combo = QComboBox()
        self._meas_ribbon_unit_combo.addItem("m", MeasureUnit.M)
        self._meas_ribbon_unit_combo.addItem("cm", MeasureUnit.CM)
        self._meas_ribbon_unit_combo.addItem("mm", MeasureUnit.MM)
        gm_scale_g.addWidget(self._meas_ribbon_scale_lbl, 0, 0)
        gm_scale_g.addWidget(self._meas_ribbon_scale_combo, 0, 1)
        gm_scale_g.addWidget(self._meas_ribbon_unit_lbl, 1, 0)
        gm_scale_g.addWidget(self._meas_ribbon_unit_combo, 1, 1)
        gm_scale.set_content_layout(gm_scale_g)
        meas_l.addWidget(gm_scale)

        gm_shapes = _reg_group("grp_shapes")
        gm_shapes_l = QHBoxLayout()
        self._meas_shape_dim_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        gm_shapes_l.addWidget(self._meas_shape_dim_btn)
        gm_shapes.set_content_layout(gm_shapes_l)
        meas_l.addWidget(gm_shapes)

        gm_obj = _reg_group("grp_objects", sep=False)
        gm_obj_l = QHBoxLayout()
        self._flatten_item_measure_btn = configure_large_ribbon_button(QToolButton(), icon_size=22)
        gm_obj_l.addWidget(self._flatten_item_measure_btn)
        gm_obj.set_content_layout(gm_obj_l)
        meas_l.addWidget(gm_obj)
        meas_l.addStretch(1)

        self._ribbon: QTabWidget | None = None
        if self._show_internal_ribbon:
            self._ribbon = QTabWidget()
            self._ribbon.setMaximumHeight(112)
            self._ribbon.addTab(self._ribbon_home, "")
            self._ribbon.addTab(self._ribbon_comment, "")
            self._ribbon.addTab(self._ribbon_measure, "")
            self._ribbon.addTab(self._ribbon_view, "")
            root.addWidget(self._ribbon)

        # Multi-document tab bar (PDF-XChange style)
        doc_tabs_row = QHBoxLayout()
        doc_tabs_row.setContentsMargins(2, 0, 2, 0)
        doc_tabs_row.setSpacing(2)
        self._doc_tab_bar = QTabBar()
        self._doc_tab_bar.setTabsClosable(True)
        self._doc_tab_bar.setExpanding(False)
        self._doc_tab_bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self._new_doc_tab_btn = QToolButton()
        self._new_doc_tab_btn.setText("+")
        self._new_doc_tab_btn.setProperty("compactIcon", True)
        self._new_doc_tab_btn.setIconSize(QSize(16, 16))
        self._new_doc_tab_btn.setFixedSize(26, 26)
        self._new_doc_tab_btn.setAutoRaise(True)
        doc_tabs_row.addWidget(self._doc_tab_bar)
        doc_tabs_row.addWidget(self._new_doc_tab_btn)
        doc_tabs_row.addStretch(1)
        root.addLayout(doc_tabs_row)

        # Compact document status strip (synced with bottom bar)
        self._doc_info_label = QLabel()
        self._doc_info_label.setProperty("muted", True)

        # Embedded QMainWindow for freely movable, floatable, and dockable tool panels
        self._workspace = QMainWindow(self)
        self._workspace.setWindowFlags(Qt.WindowType.Widget)
        self._workspace.setDockNestingEnabled(True)

        self._canvas = PdfCanvasView()
        self._workspace.setCentralWidget(self._canvas)

        dock_areas = (
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.TopDockWidgetArea
        )
        dock_features = (
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )

        # Left dock hosts Pages (Thumbnails) + Bookmarks tabs
        self._thumbnails = ThumbnailSidebar(self._lang, show_header=False)
        self._bookmarks_panel = self._build_bookmarks_panel()
        self._left_tabs = QTabWidget()
        self._left_tabs.addTab(self._thumbnails, "")
        self._left_tabs.addTab(self._bookmarks_panel, "")
        self._left_tabs.setMinimumSize(190, 160)
        self._left_tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._thumbs_dock = _SmartDockWidget(QSize(240, 460), self._workspace)
        self._thumbs_dock.setObjectName("thumbs_dock")
        self._thumbs_dock.setAllowedAreas(dock_areas)
        self._thumbs_dock.setFeatures(dock_features)
        self._thumbs_dock.setWidget(self._left_tabs)

        self._properties_panel = self._build_properties_panel()
        self._properties_panel.setMinimumSize(316, 220)
        self._properties_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._props_dock = _SmartDockWidget(QSize(348, 520), self._workspace)
        self._props_dock.setObjectName("props_dock")
        self._props_dock.setAllowedAreas(dock_areas)
        self._props_dock.setFeatures(dock_features)
        self._props_dock.setWidget(self._properties_panel)

        self._workspace.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._thumbs_dock)
        self._workspace.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._props_dock)
        self._workspace.splitDockWidget(
            self._thumbs_dock, self._props_dock, Qt.Orientation.Horizontal
        )
        self._workspace.resizeDocks(
            [self._thumbs_dock, self._props_dock], [200, 348], Qt.Orientation.Horizontal
        )

        self._props_dock.setVisible(False)
        self._properties_panel.setVisible(False)

        # Dedicated Active-Document Objects List dock (strictly tracks current tab!)
        self._objects_panel = self._build_objects_panel()
        self._objects_dock = _SmartDockWidget(QSize(260, 440), self._workspace)
        self._objects_dock.setObjectName("objects_dock")
        self._objects_dock.setAllowedAreas(dock_areas)
        self._objects_dock.setFeatures(dock_features)
        self._objects_dock.setWidget(self._objects_panel)
        self._workspace.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._objects_dock)
        self._objects_dock.setVisible(False)
        self._objects_panel.setVisible(False)

        self._dock_titlebars: list[_DockTitleBar] = []
        for dock in (self._thumbs_dock, self._props_dock, self._objects_dock):
            tb = _DockTitleBar(dock, dark=self._dark_theme, lang=self._lang)
            dock.setTitleBarWidget(tb)
            self._dock_titlebars.append(tb)

        root.addWidget(self._workspace, stretch=1)

        # PDF-XChange style bottom Document Status Bar
        self._doc_status_bar = QWidget()
        self._doc_status_bar.setObjectName("docStatusBar")
        ds_l = QHBoxLayout(self._doc_status_bar)
        ds_l.setContentsMargins(6, 2, 6, 2)
        ds_l.setSpacing(8)
        ds_l.addWidget(self._doc_info_label)
        self._cursor_coords_lbl = QLabel("X: —  Y: —")
        self._cursor_coords_lbl.setProperty("muted", True)
        ds_l.addWidget(self._cursor_coords_lbl)
        self._native_hint_lbl = QLabel("")
        self._native_hint_lbl.setObjectName("nativeAreaHintLabel")
        self._native_hint_lbl.setStyleSheet(
            "QLabel#nativeAreaHintLabel {"
            " color: #0891B2; font-weight: 600; padding: 1px 8px;"
            " border: 1px solid rgba(8, 145, 178, 0.45); border-radius: 4px;"
            " background: rgba(8, 145, 178, 0.10); }"
        )
        self._native_hint_lbl.setVisible(False)
        ds_l.addWidget(self._native_hint_lbl)
        ds_l.addStretch(1)

        self._first_page_btn = QToolButton()
        self._first_page_btn.setProperty("compactIcon", True)
        self._first_page_btn.setAutoRaise(True)
        self._first_page_btn.setIconSize(QSize(14, 14))
        self._first_page_btn.setFixedSize(24, 24)
        self._prev_btn = QPushButton("<")
        self._prev_btn.setProperty("compactIcon", True)
        self._prev_btn.setFixedSize(24, 24)
        self._page_spin = QSpinBox()
        self._page_spin.setMinimum(1)
        self._page_spin.setMaximum(1)
        self._page_spin.setFixedWidth(50)
        self._page_total_label = QLabel("/ 0")
        self._next_btn = QPushButton(">")
        self._next_btn.setProperty("compactIcon", True)
        self._next_btn.setFixedSize(24, 24)
        self._last_page_btn = QToolButton()
        self._last_page_btn.setProperty("compactIcon", True)
        self._last_page_btn.setAutoRaise(True)
        self._last_page_btn.setIconSize(QSize(14, 14))
        self._last_page_btn.setFixedSize(24, 24)
        for w in (
            self._first_page_btn,
            self._prev_btn,
            self._page_spin,
            self._page_total_label,
            self._next_btn,
            self._last_page_btn,
        ):
            ds_l.addWidget(w)
        ds_l.addStretch(1)

        self._status_zoom_out_btn = QToolButton()
        self._status_zoom_out_btn.setProperty("compactIcon", True)
        self._status_zoom_out_btn.setAutoRaise(True)
        self._status_zoom_out_btn.setIconSize(QSize(14, 14))
        self._status_zoom_out_btn.setFixedSize(24, 24)
        self._zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self._zoom_slider.setRange(0, 1000)
        self._zoom_slider.setValue(round(1000.0 * math.log(1.0 / 0.1) / math.log(640.0)))
        self._zoom_slider.setFixedWidth(100)
        self._status_zoom_in_btn = QToolButton()
        self._status_zoom_in_btn.setProperty("compactIcon", True)
        self._status_zoom_in_btn.setAutoRaise(True)
        self._status_zoom_in_btn.setIconSize(QSize(14, 14))
        self._status_zoom_in_btn.setFixedSize(24, 24)
        self._zoom_label = QLabel("100%")
        self._zoom_label.setMinimumWidth(38)
        self._zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for w in (
            self._status_zoom_out_btn,
            self._zoom_slider,
            self._status_zoom_in_btn,
            self._zoom_label,
        ):
            ds_l.addWidget(w)
        root.addWidget(self._doc_status_bar)

    def _build_bookmarks_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self._bookmarks_list = QListWidget()
        layout.addWidget(self._bookmarks_list, stretch=1)
        row = QHBoxLayout()
        self._bm_add_btn = QPushButton()
        self._bm_del_btn = QPushButton()
        row.addWidget(self._bm_add_btn)
        row.addWidget(self._bm_del_btn)
        layout.addLayout(row)
        return panel

    def _build_properties_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(0)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(4)

        # Hidden inner header (QDockWidget provides the draggable title bar)
        self._props_header = QWidget()
        header = QHBoxLayout(self._props_header)
        header.setContentsMargins(6, 4, 4, 0)
        self._props_title_label = QLabel()
        header.addWidget(self._props_title_label, stretch=1)
        self._props_close_btn = QToolButton()
        self._props_close_btn.setText("×")
        self._props_close_btn.setProperty("compactIcon", True)
        self._props_close_btn.setAutoRaise(True)
        self._props_close_btn.setFixedSize(24, 24)
        header.addWidget(self._props_close_btn)
        self._props_header.setVisible(False)
        panel_layout.addWidget(self._props_header)

        self._edit_banner = QFrame()
        self._edit_banner.setFrameShape(QFrame.Shape.StyledPanel)
        banner_layout = QHBoxLayout(self._edit_banner)
        banner_layout.setContentsMargins(6, 4, 6, 4)
        self._edit_banner_lbl = QLabel()
        self._done_edit_btn = QPushButton()
        banner_layout.addWidget(self._edit_banner_lbl, stretch=1)
        banner_layout.addWidget(self._done_edit_btn)
        self._edit_banner.setVisible(False)
        panel_layout.addWidget(self._edit_banner)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumWidth(0)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

        self._props_empty_lbl = QLabel()
        self._props_empty_lbl.setProperty("muted", True)
        self._props_empty_lbl.setWordWrap(True)
        self._props_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._props_empty_lbl.setContentsMargins(12, 24, 12, 24)
        layout.addWidget(self._props_empty_lbl)

        # Scale & Measurement calibration
        self._scale_group = QGroupBox()
        scale_form = QFormLayout(self._scale_group)
        self._scale_preset_lbl = QLabel()
        self._scale_combo = QComboBox()
        for ratio in _SCALE_PRESETS:
            self._scale_combo.addItem(f"1:{int(ratio)}", ratio)
        self._scale_combo.addItem("Custom", None)
        scale_form.addRow(self._scale_preset_lbl, self._scale_combo)

        self._active_scale_lbl = QLabel()
        self._active_scale_value = QLabel(self._session.default_calibration.label)
        scale_form.addRow(self._active_scale_lbl, self._active_scale_value)

        self._unit_lbl = QLabel()
        self._unit_combo = QComboBox()
        self._unit_combo.addItem("m", MeasureUnit.M)
        self._unit_combo.addItem("cm", MeasureUnit.CM)
        self._unit_combo.addItem("mm", MeasureUnit.MM)
        scale_form.addRow(self._unit_lbl, self._unit_combo)

        self._set_default_scale_btn = QPushButton()
        scale_form.addRow(self._set_default_scale_btn)

        self._new_meas_independent_cb = QCheckBox()
        self._independent_scale_combo = QComboBox()
        for ratio in _SCALE_PRESETS:
            self._independent_scale_combo.addItem(f"1:{int(ratio)}", ratio)
        self._independent_scale_combo.setEnabled(False)
        self._new_meas_independent_cb.toggled.connect(self._independent_scale_combo.setEnabled)
        scale_form.addRow(self._new_meas_independent_cb)
        scale_form.addRow(self._independent_scale_combo)
        layout.addWidget(self._scale_group)

        # Measurement live editor — 4 focused categories: Scale, Length, Visual Effects, Label Style
        self._meas_edit_group = QWidget()
        meas_outer = QVBoxLayout(self._meas_edit_group)
        meas_outer.setContentsMargins(0, 0, 0, 0)
        meas_outer.setSpacing(6)

        # Category 1: Scale
        self._meas_cat_scale = QGroupBox()
        self._meas_cat_scale.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        m_scale_form = QFormLayout(self._meas_cat_scale)
        m_scale_form.setContentsMargins(6, 6, 8, 6)
        m_scale_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._meas_unit_lbl = QLabel()
        self._meas_unit_combo = _configure_compact_combo(QComboBox())
        self._meas_unit_combo.addItem("m", MeasureUnit.M)
        self._meas_unit_combo.addItem("cm", MeasureUnit.CM)
        self._meas_unit_combo.addItem("mm", MeasureUnit.MM)
        m_scale_form.addRow(self._meas_unit_lbl, self._meas_unit_combo)

        self._meas_scale_combo = _configure_compact_combo(QComboBox())
        for ratio in _SCALE_PRESETS:
            self._meas_scale_combo.addItem(f"1:{int(ratio)}", ratio)
        self._meas_scale_combo.addItem("Custom", None)
        self._meas_scale_lbl = QLabel()
        m_scale_form.addRow(self._meas_scale_lbl, self._meas_scale_combo)

        self._meas_independent_cb = QCheckBox()
        m_scale_form.addRow(self._meas_independent_cb)

        self._meas_ref_lbl = QLabel()
        self._meas_ref_spin = QDoubleSpinBox()
        self._meas_ref_spin.setRange(0.001, 1_000_000.0)
        self._meas_ref_spin.setDecimals(3)
        self._meas_ref_spin.setValue(1.0)
        _configure_compact_spin(self._meas_ref_spin)
        m_scale_form.addRow(self._meas_ref_lbl, self._meas_ref_spin)

        self._meas_apply_scale_btn = QPushButton()
        self._meas_apply_scale_btn.setMinimumWidth(0)
        m_scale_form.addRow(self._meas_apply_scale_btn)
        meas_outer.addWidget(self._meas_cat_scale)

        # Category 2: Length (exact length resize, ZERO scale options)
        self._meas_cat_length = QGroupBox()
        self._meas_cat_length.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        m_len_form = QFormLayout(self._meas_cat_length)
        m_len_form.setContentsMargins(6, 6, 8, 6)
        m_len_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._meas_exact_length_lbl = QLabel()
        self._meas_exact_length_spin = QDoubleSpinBox()
        self._meas_exact_length_spin.setRange(0.001, 1_000_000.0)
        self._meas_exact_length_spin.setDecimals(3)
        self._meas_exact_length_spin.setValue(1.0)
        _configure_compact_spin(self._meas_exact_length_spin)
        m_len_form.addRow(self._meas_exact_length_lbl, self._meas_exact_length_spin)
        self._meas_apply_length_btn = QPushButton()
        self._meas_apply_length_btn.setMinimumWidth(0)
        m_len_form.addRow(self._meas_apply_length_btn)
        meas_outer.addWidget(self._meas_cat_length)

        # Category 3: Visual Effects
        self._meas_cat_visual = QGroupBox()
        self._meas_cat_visual.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._meas_vis_form = QFormLayout(self._meas_cat_visual)
        self._meas_vis_form.setContentsMargins(6, 6, 8, 6)
        self._meas_vis_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )
        self._meas_line_style_lbl = QLabel()
        self._meas_line_style_combo = _configure_compact_combo(QComboBox())
        self._meas_line_style_combo.addItem("", LineStyle.SOLID)
        self._meas_line_style_combo.addItem("", LineStyle.DASHED)
        self._meas_line_style_combo.addItem("", LineStyle.DOTTED)
        self._meas_line_style_combo.addItem("", LineStyle.WAVY)
        self._meas_line_style_combo.addItem("", LineStyle.DOUBLE)
        self._meas_vis_form.addRow(self._meas_line_style_lbl, self._meas_line_style_combo)

        self._meas_end_cap_lbl = QLabel()
        self._meas_end_cap_combo = _configure_compact_combo(QComboBox())
        for cap, _ckey in _LINE_END_CAP_I18N:
            self._meas_end_cap_combo.addItem("", cap)
        self._meas_vis_form.addRow(self._meas_end_cap_lbl, self._meas_end_cap_combo)

        self._meas_width_lbl = QLabel()
        self._meas_width_spin = QDoubleSpinBox()
        self._meas_width_spin.setRange(0.5, 12.0)
        self._meas_width_spin.setSingleStep(0.5)
        self._meas_width_spin.setValue(1.5)
        self._meas_width_spin.setSuffix(" pt")
        _configure_compact_spin(self._meas_width_spin)
        self._meas_vis_form.addRow(self._meas_width_lbl, self._meas_width_spin)

        self._meas_color_lbl = QLabel()
        self._meas_color_btn = QPushButton()
        self._meas_color_btn.setMinimumWidth(0)
        self._meas_color_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._meas_vis_form.addRow(self._meas_color_lbl, self._meas_color_btn)

        self._meas_opacity_lbl = QLabel()
        self._meas_opacity_spin = QSpinBox()
        self._meas_opacity_spin.setRange(5, 100)
        self._meas_opacity_spin.setValue(100)
        self._meas_opacity_spin.setSuffix("%")
        _configure_compact_spin(self._meas_opacity_spin)
        self._meas_vis_form.addRow(self._meas_opacity_lbl, self._meas_opacity_spin)

        self._meas_comment_lbl = QLabel()
        self._meas_comment_edit = QLineEdit()
        self._meas_comment_edit.setMinimumWidth(0)
        self._meas_vis_form.addRow(self._meas_comment_lbl, self._meas_comment_edit)
        meas_outer.addWidget(self._meas_cat_visual)

        # Category 4: Comment & Label Style
        self._meas_label_style_group = _LabelStyleEditorGroup(
            mode="measurement",
            preferences=self._prefs,
            lang=self._lang,
        )
        meas_outer.addWidget(self._meas_label_style_group)

        self._meas_edit_group.setVisible(False)
        layout.addWidget(self._meas_edit_group)

        # Annotation live editor (rich typography for TEXT/CALLOUT, captions/caps/length for lines)
        self._annot_edit_group = QGroupBox()
        self._annot_edit_group.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._annot_form = QFormLayout(self._annot_edit_group)
        self._annot_form.setContentsMargins(6, 6, 8, 6)
        self._annot_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self._annot_length_lbl = QLabel()
        self._annot_length_value_lbl = QLabel("—")
        self._annot_length_value_lbl.setObjectName("annotLengthReadout")
        self._annot_length_value_lbl.setMinimumWidth(0)
        self._annot_length_value_lbl.setStyleSheet(
            "QLabel#annotLengthReadout {"
            " font-weight: 700; padding: 2px 6px; border-radius: 4px;"
            " border: 1px solid rgba(59, 130, 246, 0.45);"
            " background-color: rgba(59, 130, 246, 0.12); }"
        )
        self._annot_form.addRow(self._annot_length_lbl, self._annot_length_value_lbl)

        self._annot_text_lbl = QLabel()
        self._annot_text_edit = _RichAnnotTextEdit()
        self._annot_text_edit.setFixedHeight(78)
        self._annot_text_edit.setMinimumWidth(0)
        self._annot_form.addRow(self._annot_text_lbl, self._annot_text_edit)

        self._annot_font_family_lbl = QLabel()
        self._annot_font_family_combo = _configure_compact_combo(QComboBox())
        for fam in ("Arial", "Calibri", "Segoe UI", "Times New Roman", "Courier New", "Verdana"):
            self._annot_font_family_combo.addItem(fam, fam)
        self._annot_form.addRow(self._annot_font_family_lbl, self._annot_font_family_combo)

        self._annot_font_lbl = QLabel()
        self._annot_font_spin = QDoubleSpinBox()
        self._annot_font_spin.setRange(6.0, 72.0)
        self._annot_font_spin.setValue(12.0)
        _configure_compact_spin(self._annot_font_spin)
        self._annot_form.addRow(self._annot_font_lbl, self._annot_font_spin)

        self._annot_style_lbl = QLabel()
        self._annot_style_row = QWidget()
        style_layout = QHBoxLayout(self._annot_style_row)
        style_layout.setContentsMargins(0, 0, 0, 0)
        style_layout.setSpacing(4)
        self._annot_bold_btn = QToolButton()
        self._annot_bold_btn.setText("B")
        self._annot_bold_btn.setCheckable(True)
        self._annot_bold_btn.setProperty("compactIcon", True)
        self._annot_bold_btn.setFixedSize(26, 26)
        bf = self._annot_bold_btn.font()
        bf.setBold(True)
        self._annot_bold_btn.setFont(bf)
        self._annot_italic_btn = QToolButton()
        self._annot_italic_btn.setText("I")
        self._annot_italic_btn.setCheckable(True)
        self._annot_italic_btn.setProperty("compactIcon", True)
        self._annot_italic_btn.setFixedSize(26, 26)
        itf = self._annot_italic_btn.font()
        itf.setItalic(True)
        self._annot_italic_btn.setFont(itf)
        self._annot_underline_btn = QToolButton()
        self._annot_underline_btn.setText("U")
        self._annot_underline_btn.setCheckable(True)
        self._annot_underline_btn.setProperty("compactIcon", True)
        self._annot_underline_btn.setFixedSize(26, 26)
        uf = self._annot_underline_btn.font()
        uf.setUnderline(True)
        self._annot_underline_btn.setFont(uf)
        self._annot_underline_color_btn = QToolButton()
        self._annot_underline_color_btn.setProperty("compactIcon", True)
        self._annot_underline_color_btn.setIconSize(QSize(16, 16))
        self._annot_underline_color_btn.setFixedSize(26, 26)
        style_layout.addWidget(self._annot_bold_btn)
        style_layout.addWidget(self._annot_italic_btn)
        style_layout.addWidget(self._annot_underline_btn)
        style_layout.addWidget(self._annot_underline_color_btn)
        style_layout.addStretch(1)
        self._annot_form.addRow(self._annot_style_lbl, self._annot_style_row)

        self._annot_align_lbl = QLabel()
        self._annot_align_combo = _configure_compact_combo(QComboBox())
        self._annot_align_combo.addItem("", TextAlign.LEFT)
        self._annot_align_combo.addItem("", TextAlign.CENTER)
        self._annot_align_combo.addItem("", TextAlign.RIGHT)
        self._annot_align_combo.addItem("", TextAlign.JUSTIFY)
        self._annot_form.addRow(self._annot_align_lbl, self._annot_align_combo)

        self._annot_text_color_lbl = QLabel()
        self._annot_text_color_btn = QPushButton()
        self._annot_text_color_btn.setMinimumWidth(0)
        self._annot_text_color_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._annot_form.addRow(self._annot_text_color_lbl, self._annot_text_color_btn)

        self._annot_bg_color_lbl = QLabel()
        self._annot_bg_color_btn = QPushButton()
        self._annot_bg_color_btn.setMinimumWidth(0)
        self._annot_bg_color_btn.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._annot_form.addRow(self._annot_bg_color_lbl, self._annot_bg_color_btn)

        self._annot_bg_opacity_lbl = QLabel()
        self._annot_bg_opacity_spin = QSpinBox()
        self._annot_bg_opacity_spin.setRange(0, 100)
        self._annot_bg_opacity_spin.setValue(85)
        self._annot_bg_opacity_spin.setSuffix("%")
        _configure_compact_spin(self._annot_bg_opacity_spin)
        self._annot_form.addRow(self._annot_bg_opacity_lbl, self._annot_bg_opacity_spin)

        self._annot_line_width_lbl = QLabel()
        self._annot_line_width_spin = QDoubleSpinBox()
        self._annot_line_width_spin.setRange(0.5, 60.0)
        self._annot_line_width_spin.setSingleStep(0.5)
        self._annot_line_width_spin.setValue(1.5)
        self._annot_line_width_spin.setSuffix(" pt")
        _configure_compact_spin(self._annot_line_width_spin)
        self._annot_form.addRow(self._annot_line_width_lbl, self._annot_line_width_spin)

        self._annot_opacity_lbl = QLabel()
        self._annot_opacity_spin = QSpinBox()
        self._annot_opacity_spin.setRange(10, 100)
        self._annot_opacity_spin.setValue(100)
        self._annot_opacity_spin.setSuffix("%")
        _configure_compact_spin(self._annot_opacity_spin)
        self._annot_form.addRow(self._annot_opacity_lbl, self._annot_opacity_spin)

        self._annot_line_style_lbl = QLabel()
        self._annot_line_style_combo = _configure_compact_combo(QComboBox())
        self._annot_line_style_combo.addItem("", LineStyle.SOLID)
        self._annot_line_style_combo.addItem("", LineStyle.DASHED)
        self._annot_line_style_combo.addItem("", LineStyle.DOTTED)
        self._annot_line_style_combo.addItem("", LineStyle.WAVY)
        self._annot_line_style_combo.addItem("", LineStyle.DOUBLE)
        self._annot_form.addRow(self._annot_line_style_lbl, self._annot_line_style_combo)

        self._annot_start_cap_lbl = QLabel()
        self._annot_start_cap_combo = _configure_compact_combo(QComboBox())
        for cap, _ckey in _LINE_END_CAP_I18N:
            self._annot_start_cap_combo.addItem("", cap)
        self._annot_form.addRow(self._annot_start_cap_lbl, self._annot_start_cap_combo)

        self._annot_end_cap_lbl = QLabel()
        self._annot_end_cap_combo = _configure_compact_combo(QComboBox())
        for cap, _ckey in _LINE_END_CAP_I18N:
            self._annot_end_cap_combo.addItem("", cap)
        self._annot_form.addRow(self._annot_end_cap_lbl, self._annot_end_cap_combo)

        self._annot_rot_lbl = QLabel()
        self._annot_rot_spin = QDoubleSpinBox()
        self._annot_rot_spin.setRange(-180.0, 180.0)
        self._annot_rot_spin.setValue(0.0)
        self._annot_rot_spin.setSuffix("°")
        _configure_compact_spin(self._annot_rot_spin)
        self._annot_form.addRow(self._annot_rot_lbl, self._annot_rot_spin)

        self._annot_w_lbl = QLabel()
        self._annot_w_spin = QDoubleSpinBox()
        self._annot_w_spin.setRange(4.0, 2000.0)
        self._annot_w_spin.setValue(100.0)
        self._annot_w_spin.setSuffix(" pt")
        _configure_compact_spin(self._annot_w_spin)
        self._annot_form.addRow(self._annot_w_lbl, self._annot_w_spin)

        self._annot_h_lbl = QLabel()
        self._annot_h_spin = QDoubleSpinBox()
        self._annot_h_spin.setRange(4.0, 2000.0)
        self._annot_h_spin.setValue(60.0)
        self._annot_h_spin.setSuffix(" pt")
        _configure_compact_spin(self._annot_h_spin)
        self._annot_form.addRow(self._annot_h_lbl, self._annot_h_spin)

        self._annot_save_custom_btn = QPushButton()
        self._annot_save_custom_btn.setMinimumWidth(0)
        self._annot_form.addRow("", self._annot_save_custom_btn)

        self._annot_edit_group.setVisible(False)
        layout.addWidget(self._annot_edit_group)

        self._annot_label_style_group = _LabelStyleEditorGroup(
            mode="line_caption",
            preferences=self._prefs,
            lang=self._lang,
        )
        self._annot_label_style_group.setVisible(False)
        layout.addWidget(self._annot_label_style_group)

        # Redaction live editor
        self._redact_edit_group = QGroupBox()
        redact_form = QFormLayout(self._redact_edit_group)
        self._redact_overlay_lbl = QLabel()
        self._redact_overlay_edit = QLineEdit()
        redact_form.addRow(self._redact_overlay_lbl, self._redact_overlay_edit)
        self._redact_fill_color_lbl = QLabel()
        self._redact_fill_color_btn = QPushButton()
        redact_form.addRow(self._redact_fill_color_lbl, self._redact_fill_color_btn)
        self._redact_edit_group.setVisible(False)
        layout.addWidget(self._redact_edit_group)

        # Stamp builder / live editor (with Recolor & Replace Color like PDF-XChange)
        self._stamp_group = QGroupBox()
        self._stamp_group.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        stamp_form = QFormLayout(self._stamp_group)
        stamp_form.setContentsMargins(6, 6, 8, 6)
        stamp_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._stamp_kind_lbl = QLabel()
        self._stamp_kind_combo = QComboBox()
        self._stamp_kind_combo.addItem("", StampKind.PRESET)
        self._stamp_kind_combo.addItem("", StampKind.TEXT)
        self._stamp_kind_combo.addItem("", StampKind.IMAGE)
        stamp_form.addRow(self._stamp_kind_lbl, self._stamp_kind_combo)

        self._stamp_preset_lbl = QLabel()
        self._stamp_preset_combo = QComboBox()
        for preset in StampPreset:
            self._stamp_preset_combo.addItem(get_preset_stamp_text(preset, self._lang), preset)
        stamp_form.addRow(self._stamp_preset_lbl, self._stamp_preset_combo)

        self._stamp_text_lbl = QLabel()
        self._stamp_text_edit = QLineEdit()
        stamp_form.addRow(self._stamp_text_lbl, self._stamp_text_edit)

        self._stamp_image_lbl = QLabel()
        img_row = QWidget()
        img_layout = QHBoxLayout(img_row)
        img_layout.setContentsMargins(0, 0, 0, 0)
        self._stamp_image_edit = QLineEdit()
        self._stamp_image_browse_btn = QPushButton()
        img_layout.addWidget(self._stamp_image_edit, stretch=1)
        img_layout.addWidget(self._stamp_image_browse_btn)
        stamp_form.addRow(self._stamp_image_lbl, img_row)

        self._stamp_color_lbl = QLabel()
        self._stamp_color_btn = QPushButton()
        stamp_form.addRow(self._stamp_color_lbl, self._stamp_color_btn)

        self._stamp_recolor_cb = QCheckBox()
        self._stamp_recolor_btn = QPushButton()
        self._stamp_recolor_rgb: tuple[float, float, float] = (0.12, 0.35, 0.78)
        self._style_color_button(self._stamp_recolor_btn, self._stamp_recolor_rgb)
        stamp_form.addRow(self._stamp_recolor_cb, self._stamp_recolor_btn)

        self._stamp_replace_cb = QCheckBox()
        rep_row_w = QWidget()
        rep_row_l = QGridLayout(rep_row_w)
        rep_row_l.setContentsMargins(0, 0, 0, 0)
        rep_row_l.setHorizontalSpacing(4)
        rep_row_l.setVerticalSpacing(3)
        self._stamp_replace_from_rgb: tuple[float, float, float] = (0.85, 0.12, 0.12)
        self._stamp_replace_to_rgb: tuple[float, float, float] = (0.12, 0.35, 0.85)
        self._stamp_replace_from_btn = QPushButton()
        self._stamp_replace_to_btn = QPushButton()
        self._style_color_button(self._stamp_replace_from_btn, self._stamp_replace_from_rgb)
        self._style_color_button(self._stamp_replace_to_btn, self._stamp_replace_to_rgb)
        self._stamp_replace_from_lbl = QLabel()
        self._stamp_replace_to_lbl = QLabel()
        rep_row_l.addWidget(self._stamp_replace_from_lbl, 0, 0)
        rep_row_l.addWidget(self._stamp_replace_from_btn, 0, 1)
        rep_row_l.addWidget(self._stamp_replace_to_lbl, 1, 0)
        rep_row_l.addWidget(self._stamp_replace_to_btn, 1, 1)
        rep_row_l.setColumnStretch(1, 1)
        stamp_form.addRow(self._stamp_replace_cb, rep_row_w)

        self._stamp_replace_tol_lbl = QLabel()
        self._stamp_replace_tol_spin = QSpinBox()
        self._stamp_replace_tol_spin.setRange(5, 80)
        self._stamp_replace_tol_spin.setValue(25)
        self._stamp_replace_tol_spin.setSuffix("%")
        stamp_form.addRow(self._stamp_replace_tol_lbl, self._stamp_replace_tol_spin)

        self._stamp_date_cb = QCheckBox()
        self._stamp_date_cb.setChecked(True)
        stamp_form.addRow("", self._stamp_date_cb)

        self._stamp_signer_lbl = QLabel()
        self._stamp_signer_edit = QLineEdit()
        stamp_form.addRow(self._stamp_signer_lbl, self._stamp_signer_edit)

        size_row = QWidget()
        size_layout = QVBoxLayout(size_row)
        size_layout.setContentsMargins(0, 0, 0, 0)
        size_layout.setSpacing(3)
        self._stamp_width_spin = QDoubleSpinBox()
        self._stamp_width_spin.setRange(16.0, 1200.0)
        self._stamp_width_spin.setDecimals(0)
        self._stamp_width_spin.setMinimumWidth(0)
        self._stamp_width_spin.setValue(180.0)
        self._stamp_width_spin.setPrefix("S: ")
        self._stamp_width_spin.setSuffix(" pt")
        self._stamp_height_spin = QDoubleSpinBox()
        self._stamp_height_spin.setRange(12.0, 800.0)
        self._stamp_height_spin.setDecimals(0)
        self._stamp_height_spin.setMinimumWidth(0)
        self._stamp_height_spin.setValue(72.0)
        self._stamp_height_spin.setPrefix("W: ")
        self._stamp_height_spin.setSuffix(" pt")
        size_layout.addWidget(self._stamp_width_spin)
        size_layout.addWidget(self._stamp_height_spin)
        self._stamp_size_lbl = QLabel()
        stamp_form.addRow(self._stamp_size_lbl, size_row)

        self._stamp_rot_lbl = QLabel()
        self._stamp_rot_spin = QDoubleSpinBox()
        self._stamp_rot_spin.setRange(-180.0, 180.0)
        self._stamp_rot_spin.setValue(0.0)
        self._stamp_rot_spin.setSuffix("°")
        stamp_form.addRow(self._stamp_rot_lbl, self._stamp_rot_spin)

        self._stamp_opacity_lbl = QLabel()
        self._stamp_opacity_spin = QSpinBox()
        self._stamp_opacity_spin.setRange(10, 100)
        self._stamp_opacity_spin.setValue(85)
        self._stamp_opacity_spin.setSuffix("%")
        stamp_form.addRow(self._stamp_opacity_lbl, self._stamp_opacity_spin)

        self._stamp_as_annot_cb = QCheckBox()
        self._stamp_as_annot_cb.setChecked(True)
        stamp_form.addRow(self._stamp_as_annot_cb)

        custom_stamp_row = QWidget()
        cs_layout = QVBoxLayout(custom_stamp_row)
        cs_layout.setContentsMargins(0, 2, 0, 0)
        cs_layout.setSpacing(3)
        self._stamp_from_sel_btn = QPushButton()
        self._stamp_from_file_btn = QPushButton()
        cs_layout.addWidget(self._stamp_from_sel_btn)
        cs_layout.addWidget(self._stamp_from_file_btn)
        stamp_form.addRow(custom_stamp_row)

        self._stamp_manage_btn = QPushButton()
        stamp_form.addRow(self._stamp_manage_btn)
        layout.addWidget(self._stamp_group)

        # Overlays list + Group / Lock / Z-order controls
        self._overlays_group = QGroupBox()
        ov_layout = QVBoxLayout(self._overlays_group)
        self._overlays_list = QListWidget()
        self._overlays_list.setMinimumHeight(110)
        ov_layout.addWidget(self._overlays_list)

        org_grid = QGridLayout()
        org_grid.setSpacing(3)
        self._group_btn = QPushButton()
        self._ungroup_btn = QPushButton()
        self._lock_btn = QPushButton()
        self._z_front_btn = QPushButton()
        self._z_up_btn = QPushButton()
        self._z_down_btn = QPushButton()
        self._z_back_btn = QPushButton()
        org_grid.addWidget(self._group_btn, 0, 0)
        org_grid.addWidget(self._ungroup_btn, 0, 1)
        org_grid.addWidget(self._lock_btn, 1, 0, 1, 2)
        org_grid.addWidget(self._z_front_btn, 2, 0)
        org_grid.addWidget(self._z_up_btn, 2, 1)
        org_grid.addWidget(self._z_down_btn, 3, 0)
        org_grid.addWidget(self._z_back_btn, 3, 1)
        self._flatten_selected_props_btn = QPushButton()
        org_grid.addWidget(self._flatten_selected_props_btn, 4, 0, 1, 2)
        ov_layout.addLayout(org_grid)

        ov_btns = QHBoxLayout()
        self._delete_overlay_btn = QPushButton()
        self._clear_overlays_btn = QPushButton()
        ov_btns.addWidget(self._delete_overlay_btn)
        ov_btns.addWidget(self._clear_overlays_btn)
        ov_layout.addLayout(ov_btns)
        layout.addWidget(self._overlays_group)

        # Detect & Convert Native PDF Object Inspector (area selection)
        self._native_edit_group = QGroupBox()
        nat_v = QVBoxLayout(self._native_edit_group)
        nat_v.setSpacing(6)
        nat_form = QFormLayout()
        nat_form.setSpacing(4)
        self._native_count_title_lbl = QLabel()
        self._native_count_lbl = QLabel("0")
        self._native_kind_title_lbl = QLabel()
        self._native_kind_lbl = QLabel("—")
        self._native_text_title_lbl = QLabel()
        self._native_text_edit = QPlainTextEdit()
        self._native_text_edit.setReadOnly(True)
        self._native_text_edit.setFixedHeight(68)
        self._native_font_title_lbl = QLabel()
        self._native_font_spin = QDoubleSpinBox()
        self._native_font_spin.setRange(5.0, 96.0)
        self._native_font_spin.setValue(11.0)
        self._native_font_spin.setSuffix(" pt")
        self._native_font_spin.setEnabled(False)
        nat_form.addRow(self._native_count_title_lbl, self._native_count_lbl)
        nat_form.addRow(self._native_kind_title_lbl, self._native_kind_lbl)
        nat_form.addRow(self._native_text_title_lbl, self._native_text_edit)
        nat_form.addRow(self._native_font_title_lbl, self._native_font_spin)
        nat_v.addLayout(nat_form)

        self._native_convert_all_btn = QPushButton()
        self._native_convert_all_btn.setProperty("primary", True)
        self._native_delete_btn = QPushButton()
        self._native_convert_selected_btn = self._native_delete_btn
        self._native_apply_btn = QPushButton()
        self._native_restore_btn = QPushButton()
        nat_v.addWidget(self._native_convert_all_btn)
        nat_v.addWidget(self._native_delete_btn)
        nat_btns = QHBoxLayout()
        nat_btns.setSpacing(6)
        nat_btns.addWidget(self._native_apply_btn)
        nat_btns.addWidget(self._native_restore_btn)
        nat_v.addLayout(nat_btns)
        self._native_edit_group.setVisible(False)
        layout.insertWidget(0, self._native_edit_group)

        layout.addStretch(1)
        scroll.setWidget(container)
        panel_layout.addWidget(scroll, stretch=1)
        return panel

    def _connect_signals(self) -> None:
        self._open_btn.clicked.connect(self._on_open_clicked)
        self._save_btn.clicked.connect(self._on_save_clicked)
        self._doc_tab_bar.currentChanged.connect(self.switch_document_tab)
        self._doc_tab_bar.tabCloseRequested.connect(
            lambda idx: self.close_tab(idx, prompt=True)
        )
        self._new_doc_tab_btn.clicked.connect(self._on_open_clicked)
        self._brush_dual_color.active_color_changed.connect(self._on_brush_dual_color_changed)
        self._brush_dual_color.recent_colors_changed.connect(self._recent_colors_strip.refresh)
        self._recent_colors_strip.color_selected.connect(self._on_recent_color_picked)
        self._annot_underline_color_btn.clicked.connect(self._on_pick_annot_underline_color)
        self._canvas.inline_text_changed.connect(self._on_inline_text_changed)
        self._brush_size_spin.valueChanged.connect(self._on_brush_controls_changed)
        self._brush_opacity_spin.valueChanged.connect(self._on_brush_controls_changed)
        self._canvas.paint_layer_changed.connect(self._on_paint_layer_changed)
        self._canvas.paint_strokes_changed.connect(self._on_paint_strokes_changed)

        self._undo_btn.clicked.connect(lambda: self._undo_stack.undo())
        self._redo_btn.clicked.connect(lambda: self._undo_stack.redo())
        self._copy_btn.clicked.connect(self.copy_selected)
        self._paste_btn.clicked.connect(self.paste_from_clipboard)
        self._dup_btn.clicked.connect(self.duplicate_selected)
        self._home_zoom_combo.currentIndexChanged.connect(self._on_home_zoom_combo_changed)
        self._home_zoom_100_btn.clicked.connect(lambda: self._canvas.set_zoom(1.0))
        self._home_rot_l_btn.clicked.connect(
            lambda: self._on_thumb_rotate(self._current_page_index, -90)
        )
        self._home_rot_r_btn.clicked.connect(
            lambda: self._on_thumb_rotate(self._current_page_index, 90)
        )
        self._native_text_btn.toggled.connect(lambda chk: self._on_native_mode_toggled("text", chk))
        self._native_objects_btn.toggled.connect(
            lambda chk: self._on_native_mode_toggled("objects", chk)
        )
        self._v_zoom_in_btn.clicked.connect(self._canvas.zoom_in)
        self._v_zoom_out_btn.clicked.connect(self._canvas.zoom_out)
        self._v_zoom_100_btn.clicked.connect(lambda: self._canvas.set_zoom(1.0))
        self._v_fit_w_btn.clicked.connect(self._canvas.fit_width)
        self._v_fit_p_btn.clicked.connect(self._canvas.fit_page)
        self._v_rot_l_btn.clicked.connect(
            lambda: self._on_thumb_rotate(self._current_page_index, -90)
        )
        self._v_rot_r_btn.clicked.connect(
            lambda: self._on_thumb_rotate(self._current_page_index, 90)
        )
        self._v_thumbs_btn.toggled.connect(self.set_thumbnails_visible)
        self._v_props_btn.toggled.connect(self.set_properties_visible)
        self._v_objects_btn.toggled.connect(self.set_objects_visible)
        self._v_bookmarks_btn.clicked.connect(self._show_bookmarks_tab)
        self._v_statusbar_btn.toggled.connect(self._doc_status_bar.setVisible)
        self._fullscreen_btn.clicked.connect(self.fullscreen_requested.emit)
        self._view_shortcuts_btn.clicked.connect(self.shortcuts_requested.emit)
        self._flatten_item_comment_btn.clicked.connect(self.flatten_selected_element)
        self._flatten_item_measure_btn.clicked.connect(self.flatten_selected_element)
        self._flatten_selected_props_btn.clicked.connect(self.flatten_selected_element)
        self._native_convert_all_btn.clicked.connect(
            lambda: self.convert_native_objects_to_editable()
        )
        self._native_apply_btn.clicked.connect(self._on_apply_native_edit)
        self._native_delete_btn.clicked.connect(self._on_delete_native_object)
        self._native_restore_btn.clicked.connect(self._on_restore_native_object)
        self._first_page_btn.clicked.connect(lambda: self.go_to_page(0))
        self._last_page_btn.clicked.connect(
            lambda: self.go_to_page(max(0, self._session.page_count - 1))
        )
        self._status_zoom_out_btn.clicked.connect(self._canvas.zoom_out)
        self._status_zoom_in_btn.clicked.connect(self._canvas.zoom_in)
        self._zoom_slider.sliderPressed.connect(self._canvas.begin_interactive_zoom)
        self._zoom_slider.sliderReleased.connect(self._canvas.end_interactive_zoom)
        self._zoom_slider.valueChanged.connect(self._on_zoom_slider_changed)
        self._canvas.cursor_coords_changed.connect(self._on_cursor_coords_changed)
        self._canvas.native_object_selected.connect(self._on_native_object_selected)
        self._canvas.native_object_changed.connect(self._on_native_object_changed)
        self._canvas.native_object_copy_requested.connect(self.copy_native_object_to_clipboard)
        self._canvas.native_object_convert_requested.connect(self._on_native_object_convert)
        self._canvas.native_object_context_menu_requested.connect(
            self._on_native_object_context_menu
        )
        self._canvas.native_area_selected.connect(self._on_native_area_selected)
        self._canvas.native_area_cancelled.connect(self._on_native_area_cancelled)
        self._recent_menu.aboutToShow.connect(self._rebuild_recent_menu)
        self._send_to_menu.aboutToShow.connect(self._rebuild_send_to_menu)
        self._shapes_menu.aboutToShow.connect(self._rebuild_shapes_menu)
        self._custom_shapes_menu.aboutToShow.connect(self._rebuild_custom_shapes_menu)
        self._shape_dim_btn.clicked.connect(self.open_exact_shape_dialog)
        self._meas_shape_dim_btn.clicked.connect(self.open_exact_shape_dialog)
        self._meas_ribbon_scale_combo.currentIndexChanged.connect(
            self._on_ribbon_scale_preset_changed
        )
        self._meas_ribbon_unit_combo.currentIndexChanged.connect(self._on_ribbon_unit_changed)

        QShortcut(QKeySequence.StandardKey.Open, self, self._on_open_clicked)
        QShortcut(QKeySequence.StandardKey.Save, self, self._on_save_clicked)
        QShortcut(QKeySequence("Ctrl+0"), self, self._canvas.fit_page)
        QShortcut(QKeySequence("Ctrl+1"), self, self._canvas.fit_width)
        QShortcut(QKeySequence.StandardKey.ZoomIn, self, self._canvas.zoom_in)
        QShortcut(QKeySequence.StandardKey.ZoomOut, self, self._canvas.zoom_out)
        QShortcut(QKeySequence.StandardKey.Undo, self, lambda: self._undo_stack.undo())
        QShortcut(QKeySequence.StandardKey.Redo, self, lambda: self._undo_stack.redo())
        QShortcut(QKeySequence.StandardKey.Copy, self, self.copy_selected)
        QShortcut(QKeySequence("Ctrl+Shift+C"), self, self.copy_style_from_selected)
        QShortcut(QKeySequence("Ctrl+Shift+V"), self, self.paste_style_to_selected)
        QShortcut(QKeySequence("Ctrl+D"), self, self.duplicate_selected)

        self._prev_btn.clicked.connect(lambda: self.go_to_page(self._current_page_index - 1))
        self._next_btn.clicked.connect(lambda: self.go_to_page(self._current_page_index + 1))
        self._page_spin.valueChanged.connect(lambda val: self.go_to_page(val - 1))

        self._zoom_in_btn.clicked.connect(self._canvas.zoom_in)
        self._zoom_out_btn.clicked.connect(self._canvas.zoom_out)
        self._fit_width_btn.clicked.connect(self._canvas.fit_width)
        self._fit_page_btn.clicked.connect(self._canvas.fit_page)
        self._canvas.zoom_changed.connect(self._on_zoom_changed)

        self._toggle_thumbs_btn.toggled.connect(self.set_thumbnails_visible)
        self._toggle_props_btn.toggled.connect(self.set_properties_visible)
        self._reset_layout_btn.clicked.connect(self.reset_dock_layout)
        self._thumbs_dock.toggleViewAction().toggled.connect(self._on_thumbs_dock_toggled)
        self._props_dock.toggleViewAction().toggled.connect(self._on_props_dock_toggled)
        self._thumbs_dock.dockLocationChanged.connect(self._on_thumbs_dock_location_changed)
        self._props_dock.dockLocationChanged.connect(self._on_props_dock_location_changed)
        self._thumbs_dock.topLevelChanged.connect(
            lambda fl: self._on_dock_top_level_changed(self._thumbs_dock, fl)
        )
        self._props_dock.topLevelChanged.connect(
            lambda fl: self._on_dock_top_level_changed(self._props_dock, fl)
        )
        self._thumbnails.close_requested.connect(lambda: self.set_thumbnails_visible(False))
        self._props_close_btn.clicked.connect(lambda: self.set_properties_visible(False))
        self._done_edit_btn.clicked.connect(self._exit_edit_mode)

        for mode, btn in self._mode_buttons.items():
            btn.clicked.connect(lambda checked, m=mode: self.set_mode(m) if checked else None)

        self._thumbnails.page_selected.connect(self.go_to_page)
        self._thumbnails.rotate_requested.connect(self._on_thumb_rotate)
        self._thumbnails.move_requested.connect(self._on_thumb_move)
        self._thumbnails.delete_requested.connect(self._on_thumb_delete)

        self._bookmarks_list.itemClicked.connect(self._on_bookmark_clicked)
        self._bm_add_btn.clicked.connect(self._on_add_bookmark_clicked)
        self._bm_del_btn.clicked.connect(self._on_delete_bookmark_clicked)

        self._scale_combo.currentIndexChanged.connect(self._on_scale_preset_changed)
        self._unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        self._set_default_scale_btn.clicked.connect(self._on_set_default_scale_clicked)

        self._meas_unit_combo.currentIndexChanged.connect(self._on_meas_editor_changed)
        self._meas_scale_combo.currentIndexChanged.connect(self._on_meas_scale_preset_changed)
        self._meas_line_style_combo.currentIndexChanged.connect(self._on_meas_editor_changed)
        self._meas_end_cap_combo.currentIndexChanged.connect(self._on_meas_editor_changed)
        self._meas_comment_edit.textEdited.connect(self._on_meas_editor_changed)
        self._meas_width_spin.valueChanged.connect(self._on_meas_editor_changed)
        self._meas_opacity_spin.valueChanged.connect(self._on_meas_editor_changed)
        self._meas_color_btn.clicked.connect(self._on_pick_meas_color)
        self._meas_independent_cb.toggled.connect(self._on_meas_independent_toggled)
        self._meas_apply_scale_btn.clicked.connect(self._on_apply_ref_length_scale)
        self._meas_apply_length_btn.clicked.connect(self._on_apply_exact_length_clicked)
        self._meas_label_style_group.style_changed.connect(self._on_meas_label_style_changed)
        self._meas_label_style_group.reset_position_requested.connect(
            self._on_reset_meas_label_position
        )

        self._annot_text_edit.textEdited.connect(self._on_annot_editor_changed)
        self._annot_font_family_combo.currentIndexChanged.connect(self._on_annot_editor_changed)
        self._annot_font_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_bold_btn.toggled.connect(self._on_annot_editor_changed)
        self._annot_italic_btn.toggled.connect(self._on_annot_editor_changed)
        self._annot_underline_btn.toggled.connect(self._on_annot_editor_changed)
        self._annot_align_combo.currentIndexChanged.connect(self._on_annot_editor_changed)
        self._annot_text_color_btn.clicked.connect(self._on_pick_annot_text_color)
        self._annot_bg_color_btn.clicked.connect(self._on_pick_annot_bg_color)
        self._annot_bg_opacity_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_line_width_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_opacity_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_line_style_combo.currentIndexChanged.connect(self._on_annot_editor_changed)
        self._annot_start_cap_combo.currentIndexChanged.connect(self._on_annot_editor_changed)
        self._annot_end_cap_combo.currentIndexChanged.connect(self._on_annot_editor_changed)
        self._annot_rot_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_w_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_h_spin.valueChanged.connect(self._on_annot_editor_changed)
        self._annot_save_custom_btn.clicked.connect(self.save_selected_as_custom_shape)
        self._annot_label_style_group.style_changed.connect(self._on_annot_label_style_changed)
        self._annot_label_style_group.reset_position_requested.connect(
            self._on_reset_annot_label_position
        )
        self._redact_overlay_edit.textEdited.connect(self._on_redact_editor_changed)
        self._redact_fill_color_btn.clicked.connect(self._on_pick_redact_color)

        self._stamp_kind_combo.currentIndexChanged.connect(self._on_stamp_kind_changed)
        self._stamp_preset_combo.currentIndexChanged.connect(self._on_stamp_control_changed)
        self._stamp_text_edit.textEdited.connect(self._on_stamp_control_changed)
        self._stamp_image_edit.textEdited.connect(self._on_stamp_control_changed)
        self._stamp_image_browse_btn.clicked.connect(self._on_browse_stamp_image)
        self._stamp_date_cb.toggled.connect(self._on_stamp_control_changed)
        self._stamp_signer_edit.textEdited.connect(self._on_stamp_control_changed)
        self._stamp_width_spin.valueChanged.connect(self._on_stamp_control_changed)
        self._stamp_height_spin.valueChanged.connect(self._on_stamp_control_changed)
        self._stamp_rot_spin.valueChanged.connect(self._on_stamp_control_changed)
        self._stamp_opacity_spin.valueChanged.connect(self._on_stamp_control_changed)
        self._stamp_as_annot_cb.toggled.connect(self._on_stamp_control_changed)
        self._stamp_color_btn.clicked.connect(self._on_pick_stamp_color)
        self._stamp_recolor_cb.toggled.connect(self._on_stamp_control_changed)
        self._stamp_recolor_btn.clicked.connect(lambda: self._on_pick_stamp_effect_color("recolor"))
        self._stamp_replace_cb.toggled.connect(self._on_stamp_control_changed)
        self._stamp_replace_from_btn.clicked.connect(
            lambda: self._on_pick_stamp_effect_color("from")
        )
        self._stamp_replace_to_btn.clicked.connect(lambda: self._on_pick_stamp_effect_color("to"))
        self._stamp_replace_tol_spin.valueChanged.connect(self._on_stamp_control_changed)
        self._stamp_from_sel_btn.clicked.connect(lambda: self.create_stamp_from_selection())
        self._stamp_from_file_btn.clicked.connect(lambda: self.create_stamp_from_file())
        self._stamp_manage_btn.clicked.connect(self.open_stamp_manager)

        self._group_btn.clicked.connect(self.group_selected)
        self._ungroup_btn.clicked.connect(self.ungroup_selected)
        self._lock_btn.clicked.connect(self.toggle_lock_selected)
        self._z_front_btn.clicked.connect(lambda: self.change_selected_z_order("front"))
        self._z_up_btn.clicked.connect(lambda: self.change_selected_z_order("forward"))
        self._z_down_btn.clicked.connect(lambda: self.change_selected_z_order("backward"))
        self._z_back_btn.clicked.connect(lambda: self.change_selected_z_order("back"))

        self._delete_overlay_btn.clicked.connect(self._on_delete_selected_overlay)
        self._clear_overlays_btn.clicked.connect(self.clear_overlays)
        self._overlays_list.itemDoubleClicked.connect(self._on_overlay_list_double_clicked)

        self._canvas.calibration_segment_picked.connect(self._on_calibration_segment_picked)
        self._canvas.measurement_created.connect(self._on_canvas_measurement_created)
        self._canvas.measurement_preview.connect(self._on_canvas_measurement_preview)
        self._canvas.measurement_changed.connect(self._on_canvas_measurement_changed)
        self._canvas.context_menu_requested.connect(self._on_canvas_context_menu)
        self._canvas.stamp_place_requested.connect(self._on_stamp_place_requested)
        self._canvas.stamp_changed.connect(self._on_canvas_stamp_changed)
        self._canvas.annotation_created.connect(self._on_canvas_annotation_created)
        self._canvas.annotation_changed.connect(self._on_canvas_annotation_changed)
        self._canvas.redaction_created.connect(self._on_canvas_redaction_created)
        self._canvas.redaction_changed.connect(self._on_canvas_redaction_changed)
        self._canvas.element_edit_requested.connect(self.edit_element)
        self._canvas.element_selected.connect(self._on_canvas_element_selected)
        self._canvas.selection_cleared.connect(self._on_canvas_selection_cleared)
        self._canvas.delete_selected_requested.connect(self._on_delete_selected_overlay)
        self._canvas.copy_requested.connect(self.copy_selected)
        self._canvas.copy_style_requested.connect(self.copy_style_from_selected)
        self._canvas.duplicate_requested.connect(self.duplicate_selected)
        self._canvas.paste_requested.connect(self.paste_from_clipboard)
        self._canvas.paste_style_requested.connect(self.paste_style_to_selected)
        self._canvas.group_requested.connect(self.group_selected)
        self._canvas.ungroup_requested.connect(self.ungroup_selected)
        self._canvas.lock_toggle_requested.connect(self.toggle_lock_selected)
        self._canvas.mode_shortcut_requested.connect(self._on_mode_shortcut)
        self._canvas.pdf_file_dropped.connect(self._on_pdf_dropped)
        self._grid_mode_btn.toggled.connect(self._on_grid_mode_toggled)

    # ------------------------------------------------------------------
    # i18n
    # ------------------------------------------------------------------

    def retranslate_ui(self, lang: str) -> None:
        self._lang = lang if lang in ("pl", "en") else "en"
        self._update_save_button_label()
        self._open_btn.setText(self._t("viewer_open_pdf"))
        self._open_btn.setToolTip(f"{self._t('viewer_open_pdf')} (Ctrl+O)")
        self._recent_btn.setText(self._t("viewer_recent_files"))
        self._recent_btn.setToolTip(self._t("viewer_recent_files"))
        self._save_btn.setToolTip(f"{self._t('viewer_save_copy')} (Ctrl+S)")
        self._send_to_btn.setText(self._t("viewer_send_to"))
        self._send_to_btn.setToolTip(self._t("viewer_send_to"))
        self._flatten_save_cb.setText(self._t("viewer_flatten_on_save"))
        self._undo_btn.setToolTip(f"{self._t('viewer_undo')} (Ctrl+Z)")
        self._redo_btn.setToolTip(f"{self._t('viewer_redo')} (Ctrl+Y)")
        self._copy_btn.setText(self._t("viewer_copy"))
        self._copy_btn.setToolTip(f"{self._t('viewer_copy')} (Ctrl+C)")
        self._paste_btn.setText(self._t("viewer_paste"))
        self._paste_btn.setToolTip(f"{self._t('viewer_paste')} (Ctrl+V)")
        self._dup_btn.setText(self._t("viewer_duplicate"))
        self._dup_btn.setToolTip(f"{self._t('viewer_duplicate')} (Ctrl+D)")
        self._zoom_out_btn.setToolTip(f"{self._t('view_zoom_out')} (Ctrl+-)")
        self._zoom_in_btn.setToolTip(f"{self._t('view_zoom_in')} (Ctrl++)")
        self._home_zoom_100_btn.setToolTip(self._t("view_zoom_100"))
        self._fit_width_btn.setToolTip(f"{self._t('viewer_fit_width')} (Ctrl+1)")
        self._fit_page_btn.setToolTip(f"{self._t('viewer_fit_page')} (Ctrl+0)")
        self._home_rot_l_btn.setToolTip(self._t("view_rotate_left"))
        self._home_rot_r_btn.setToolTip(self._t("view_rotate_right"))
        self._toggle_thumbs_btn.setText(self._t("viewer_toggle_thumbs"))
        self._toggle_thumbs_btn.setToolTip(self._t("viewer_toggle_thumbs"))
        self._toggle_props_btn.setText(self._t("viewer_toggle_props"))
        self._toggle_props_btn.setToolTip(self._t("viewer_toggle_props"))
        self._props_empty_lbl.setText(self._t("props_empty_hint"))
        self._annot_underline_color_btn.setToolTip(self._t("viewer_annot_underline_color"))
        if hasattr(self, "_brush_dual_color"):
            self._brush_dual_color.retranslate_ui(self._lang)
        if hasattr(self, "_recent_colors_strip"):
            self._recent_colors_strip.retranslate_ui(self._lang)
        if hasattr(self, "_objects_dock"):
            self._objects_dock.setWindowTitle(self._t("objects_dock_title"))
            self._objects_search.setPlaceholderText(self._t("objects_search_placeholder"))
            cur_f = self._objects_filter_combo.currentData()
            self._objects_filter_combo.blockSignals(True)
            self._objects_filter_combo.clear()
            for fk, tk in (
                ("all", "objects_filter_all"),
                ("measurement", "objects_filter_meas"),
                ("annotation", "objects_filter_annot"),
                ("stamp", "objects_filter_stamp"),
                ("redaction", "objects_filter_redact"),
                ("flattened", "objects_filter_flat"),
            ):
                self._objects_filter_combo.addItem(self._t(tk), fk)
            fi = self._objects_filter_combo.findData(cur_f)
            self._objects_filter_combo.setCurrentIndex(fi if fi >= 0 else 0)
            self._objects_filter_combo.blockSignals(False)
        self._reset_layout_btn.setText(self._t("viewer_reset_layout"))
        self._reset_layout_btn.setToolTip(self._t("viewer_reset_layout"))
        self._native_text_btn.setText(self._t("native_edit_text"))
        self._native_text_btn.setToolTip(self._t("native_edit_text_tip"))
        self._native_objects_btn.setText(self._t("native_edit_objects"))
        self._native_objects_btn.setToolTip(self._t("native_edit_objects_tip"))
        self._v_zoom_in_btn.setText(self._t("view_zoom_in"))
        self._v_zoom_out_btn.setText(self._t("view_zoom_out"))
        self._v_zoom_100_btn.setText(self._t("view_zoom_100"))
        self._v_fit_w_btn.setText(self._t("viewer_fit_width"))
        self._v_fit_p_btn.setText(self._t("viewer_fit_page"))
        self._v_rot_l_btn.setText(self._t("view_rotate_left"))
        self._v_rot_r_btn.setText(self._t("view_rotate_right"))
        self._v_thumbs_btn.setText(self._t("viewer_toggle_thumbs"))
        self._v_props_btn.setText(self._t("viewer_toggle_props"))
        self._v_objects_btn.setText(self._t("objects_dock_title"))
        self._v_objects_btn.setToolTip(self._t("objects_dock_tip"))
        self._v_bookmarks_btn.setText(self._t("viewer_bookmarks_title"))
        self._v_statusbar_btn.setText(self._t("view_status_bar"))
        self._fullscreen_btn.setText(self._t("view_fullscreen"))
        self._view_shortcuts_btn.setText(self._t("shortcuts_btn"))
        self._flatten_item_comment_btn.setText(self._t("viewer_flatten_item"))
        self._flatten_item_comment_btn.setToolTip(self._t("viewer_flatten_item_tip"))
        self._flatten_item_measure_btn.setText(self._t("viewer_flatten_item"))
        self._flatten_item_measure_btn.setToolTip(self._t("viewer_flatten_item_tip"))
        self._flatten_selected_props_btn.setText(self._t("viewer_flatten_item"))
        self._native_edit_group.setTitle(self._t("native_edit_group"))
        self._native_count_title_lbl.setText(self._t("native_field_count"))
        self._native_kind_title_lbl.setText(self._t("native_field_kind"))
        self._native_text_title_lbl.setText(self._t("native_field_text"))
        self._native_font_title_lbl.setText(self._t("native_field_font"))
        self._native_convert_all_btn.setText(self._t("native_convert_all_btn"))
        self._native_apply_btn.setText(self._t("native_apply_btn"))
        self._native_delete_btn.setText(self._t("native_convert_selected_btn"))
        self._native_restore_btn.setText(self._t("native_clear_detected_btn"))
        self._refresh_native_area_hint()
        for grp, key in self._ribbon_groups:
            grp.set_title(self._t(key))
        self._new_doc_tab_btn.setToolTip(self._t("viewer_new_doc_tab"))
        set_extended_tooltip(self._new_doc_tab_btn, self._t("ext_tip_new_tab"))
        self._brush_color_btn.setToolTip(self._t("viewer_brush_color"))
        self._brush_size_lbl.setText(self._t("viewer_brush_size"))
        self._brush_size_spin.setToolTip(self._t("viewer_brush_size").rstrip(":"))
        set_extended_tooltip(self._brush_size_spin, self._t("ext_tip_brush_size"))
        self._brush_opacity_lbl.setText(self._t("viewer_brush_opacity"))
        self._brush_opacity_spin.setToolTip(self._t("viewer_brush_opacity").rstrip(":"))
        set_extended_tooltip(self._brush_opacity_spin, self._t("ext_tip_brush_opacity"))
        self._props_close_btn.setToolTip(self._t("viewer_close_panel"))
        self._done_edit_btn.setText(self._t("viewer_props_done_edit"))

        # Wire 2-second extended tooltips across all View, Ribbon, and Status controls
        ext_widget_map: tuple[tuple[QWidget, str], ...] = (
            (self._open_btn, "ext_tip_open"),
            (self._save_btn, "ext_tip_save"),
            (self._undo_btn, "ext_tip_undo"),
            (self._redo_btn, "ext_tip_redo"),
            (self._copy_btn, "ext_tip_copy"),
            (self._paste_btn, "ext_tip_paste"),
            (self._dup_btn, "ext_tip_duplicate"),
            (self._toggle_thumbs_btn, "ext_tip_thumbs"),
            (self._toggle_props_btn, "ext_tip_props"),
            (self._native_text_btn, "ext_tip_native_text"),
            (self._native_objects_btn, "ext_tip_native_objects"),
            (self._v_zoom_in_btn, "ext_tip_zoom_in"),
            (self._v_zoom_out_btn, "ext_tip_zoom_out"),
            (self._v_zoom_100_btn, "ext_tip_zoom_100"),
            (self._v_fit_w_btn, "ext_tip_fit_width"),
            (self._v_fit_p_btn, "ext_tip_fit_page"),
            (self._v_rot_l_btn, "ext_tip_rotate_left"),
            (self._v_rot_r_btn, "ext_tip_rotate_right"),
            (self._v_thumbs_btn, "ext_tip_thumbs"),
            (self._v_props_btn, "ext_tip_props"),
            (self._v_objects_btn, "ext_tip_objects"),
            (self._v_bookmarks_btn, "ext_tip_bookmarks"),
            (self._v_statusbar_btn, "ext_tip_statusbar"),
            (self._reset_layout_btn, "ext_tip_reset_layout"),
            (self._grid_mode_btn, "ext_tip_grid"),
            (self._fullscreen_btn, "ext_tip_fullscreen"),
            (self._view_shortcuts_btn, "ext_tip_shortcuts"),
            (self._flatten_item_comment_btn, "ext_tip_flatten_item"),
            (self._flatten_item_measure_btn, "ext_tip_flatten_item"),
            (self._flatten_selected_props_btn, "ext_tip_flatten_item"),
            (self._shapes_btn, "ext_tip_shapes"),
            (self._custom_shapes_btn, "ext_tip_custom_shapes"),
            (self._shape_dim_btn, "ext_tip_shape_dim"),
            (self._meas_shape_dim_btn, "ext_tip_shape_dim"),
            (self._meas_ribbon_scale_combo, "ext_tip_scale_combo"),
            (self._meas_ribbon_unit_combo, "ext_tip_unit_combo"),
            (self._first_page_btn, "ext_tip_first_page"),
            (self._prev_btn, "ext_tip_prev_page"),
            (self._page_spin, "ext_tip_page_spin"),
            (self._next_btn, "ext_tip_next_page"),
            (self._last_page_btn, "ext_tip_last_page"),
            (self._status_zoom_out_btn, "ext_tip_zoom_out"),
            (self._zoom_slider, "ext_tip_zoom_slider"),
            (self._status_zoom_in_btn, "ext_tip_zoom_in"),
            (self._cursor_coords_lbl, "ext_tip_cursor_coords"),
            (self._doc_info_label, "ext_tip_doc_info"),
        )
        for widget, ext_key in ext_widget_map:
            set_extended_tooltip(widget, self._t(ext_key))
        for z_combo in self._synced_zoom_combos:
            z_combo.setToolTip(self._t("grp_zoom"))
            set_extended_tooltip(z_combo, self._t("ext_tip_zoom_combo"))
        self._meas_ribbon_scale_combo.setToolTip(self._t("viewer_scale_preset").rstrip(":"))
        self._meas_ribbon_unit_combo.setToolTip(self._t("viewer_unit").rstrip(":"))
        self._first_page_btn.setToolTip("<<")
        self._prev_btn.setToolTip("<")
        self._page_spin.setToolTip(self._t("viewer_pages_title"))
        self._next_btn.setToolTip(">")
        self._last_page_btn.setToolTip(">>")
        self._status_zoom_out_btn.setToolTip(f"{self._t('view_zoom_out')} (Ctrl+-)")
        self._status_zoom_in_btn.setToolTip(f"{self._t('view_zoom_in')} (Ctrl++)")
        self._zoom_slider.setToolTip(self._t("grp_zoom"))
        self._cursor_coords_lbl.setToolTip(self._t("grp_measurements"))
        self._doc_info_label.setToolTip(self._t("bs_doc_props"))
        self._v_thumbs_btn.setToolTip(self._t("viewer_toggle_thumbs"))
        self._v_props_btn.setToolTip(self._t("viewer_toggle_props"))
        self._v_bookmarks_btn.setToolTip(self._t("viewer_bookmarks_title"))
        self._v_statusbar_btn.setToolTip(self._t("view_status_bar"))
        self._fullscreen_btn.setToolTip(f"{self._t('view_fullscreen')} (F11)")
        self._view_shortcuts_btn.setToolTip(self._t("shortcuts_btn"))

        mode_keys = {
            ViewerMode.SELECT: "viewer_mode_select",
            ViewerMode.PAN: "viewer_mode_pan",
            ViewerMode.CALIBRATE: "viewer_mode_calibrate",
            ViewerMode.DISTANCE: "viewer_mode_distance",
            ViewerMode.POLYLINE: "viewer_mode_polyline",
            ViewerMode.AREA: "viewer_mode_area",
            ViewerMode.ANGLE: "viewer_mode_angle",
            ViewerMode.STAMP: "viewer_mode_stamp",
            ViewerMode.TEXT: "viewer_mode_text",
            ViewerMode.TYPEWRITER: "viewer_mode_typewriter",
            ViewerMode.CALLOUT: "viewer_mode_callout",
            ViewerMode.ARROW: "viewer_mode_arrow",
            ViewerMode.LINE: "viewer_mode_line",
            ViewerMode.HIGHLIGHT: "viewer_mode_highlight",
            ViewerMode.UNDERLINE: "viewer_mode_underline",
            ViewerMode.STRIKETHROUGH: "viewer_mode_strikethrough",
            ViewerMode.PENCIL: "viewer_mode_pencil",
            ViewerMode.PEN: "viewer_mode_pen",
            ViewerMode.FINELINER: "viewer_mode_fineliner",
            ViewerMode.BRUSH: "viewer_mode_brush",
            ViewerMode.CRAYON: "viewer_mode_crayon",
            ViewerMode.WATERCOLOR: "viewer_mode_watercolor",
            ViewerMode.MARKER: "viewer_mode_marker",
            ViewerMode.SPRAY: "viewer_mode_spray",
            ViewerMode.ERASER: "viewer_mode_eraser",
            ViewerMode.POLYLINE_SHAPE: "viewer_mode_polyline_shape",
            ViewerMode.POLYGON_FREE: "viewer_mode_polygon",
            ViewerMode.CLOUD: "viewer_mode_cloud",
            ViewerMode.NOTE: "viewer_mode_note",
            ViewerMode.REDACT: "viewer_mode_redact",
        }
        mode_ext_keys = {
            ViewerMode.SELECT: "ext_tip_select",
            ViewerMode.PAN: "ext_tip_pan",
            ViewerMode.CALIBRATE: "ext_tip_calibrate",
            ViewerMode.DISTANCE: "ext_tip_distance",
            ViewerMode.POLYLINE: "ext_tip_polyline",
            ViewerMode.AREA: "ext_tip_area",
            ViewerMode.ANGLE: "ext_tip_angle",
            ViewerMode.STAMP: "ext_tip_stamp",
            ViewerMode.TEXT: "ext_tip_text",
            ViewerMode.TYPEWRITER: "ext_tip_typewriter",
            ViewerMode.CALLOUT: "ext_tip_callout",
            ViewerMode.ARROW: "ext_tip_arrow",
            ViewerMode.LINE: "ext_tip_line",
            ViewerMode.HIGHLIGHT: "ext_tip_highlight",
            ViewerMode.UNDERLINE: "ext_tip_underline",
            ViewerMode.STRIKETHROUGH: "ext_tip_strikethrough",
            ViewerMode.PENCIL: "ext_tip_pencil",
            ViewerMode.PEN: "ext_tip_pen",
            ViewerMode.FINELINER: "ext_tip_fineliner",
            ViewerMode.BRUSH: "ext_tip_brush",
            ViewerMode.CRAYON: "ext_tip_crayon",
            ViewerMode.WATERCOLOR: "ext_tip_watercolor",
            ViewerMode.MARKER: "ext_tip_marker",
            ViewerMode.SPRAY: "ext_tip_spray",
            ViewerMode.ERASER: "ext_tip_eraser",
            ViewerMode.POLYLINE_SHAPE: "ext_tip_polyline_shape",
            ViewerMode.POLYGON_FREE: "ext_tip_polygon_free",
            ViewerMode.CLOUD: "ext_tip_cloud",
            ViewerMode.NOTE: "ext_tip_note",
            ViewerMode.REDACT: "ext_tip_redact",
        }
        action_ext_keys = {
            "viewer_copy": "ext_tip_copy",
            "viewer_paste": "ext_tip_paste",
            "viewer_duplicate": "ext_tip_duplicate",
            "viewer_delete_short": "ext_tip_delete",
            "view_zoom_out": "ext_tip_zoom_out",
            "view_zoom_in": "ext_tip_zoom_in",
            "view_zoom_100": "ext_tip_zoom_100",
            "viewer_fit_width": "ext_tip_fit_width",
            "viewer_fit_page": "ext_tip_fit_page",
            "view_rotate_left": "ext_tip_rotate_left",
            "view_rotate_right": "ext_tip_rotate_right",
        }
        for mode, btn in self._mode_buttons.items():
            if mode in mode_keys:
                label = self._t(mode_keys[mode])
                btn.setText(label)
                btn.setToolTip(label)
                if mode in mode_ext_keys:
                    set_extended_tooltip(btn, self._t(mode_ext_keys[mode]))
        for mode, btn_list in self._synced_mode_buttons.items():
            if mode in mode_keys:
                label = self._t(mode_keys[mode])
                ext_txt = self._t(mode_ext_keys[mode]) if mode in mode_ext_keys else ""
                for b in btn_list:
                    b.setText(label)
                    b.setToolTip(label)
                    if ext_txt:
                        set_extended_tooltip(b, ext_txt)
        for btn, _icon_name, tkey in self._synced_action_buttons:
            label = self._t(tkey)
            btn.setText(label)
            btn.setToolTip(label)
            if tkey in action_ext_keys:
                set_extended_tooltip(btn, self._t(action_ext_keys[tkey]))
        for mode, qbtn in self._quick_mode_buttons.items():
            if mode in mode_keys:
                label = self._t(mode_keys[mode])
                qbtn.setText(label)
                qbtn.setToolTip(label)
                if mode in mode_ext_keys:
                    set_extended_tooltip(qbtn, self._t(mode_ext_keys[mode]))

        if self._ribbon is not None:
            self._ribbon.setTabText(0, self._t("ribbon_home"))
            self._ribbon.setTabText(1, self._t("ribbon_comment"))
            self._ribbon.setTabText(2, self._t("ribbon_measure"))
            self._ribbon.setTabText(3, self._t("ribbon_view"))
        self._shapes_btn.setText(self._t("viewer_shapes_btn"))
        self._shapes_btn.setToolTip(self._t("viewer_shapes_btn"))
        self._custom_shapes_btn.setText(self._t("viewer_custom_shapes_btn"))
        self._custom_shapes_btn.setToolTip(self._t("viewer_custom_shapes_btn"))
        self._shape_dim_btn.setText(self._t("viewer_shape_by_dim"))
        self._shape_dim_btn.setToolTip(self._t("viewer_shape_by_dim"))
        self._meas_shape_dim_btn.setText(self._t("viewer_shape_by_dim"))
        self._meas_shape_dim_btn.setToolTip(self._t("viewer_shape_by_dim"))
        self._meas_ribbon_scale_lbl.setText(self._t("viewer_scale_preset"))
        self._meas_ribbon_unit_lbl.setText(self._t("viewer_unit"))
        rc_idx = self._meas_ribbon_scale_combo.count() - 1
        if rc_idx >= 0 and self._meas_ribbon_scale_combo.itemData(rc_idx) is None:
            self._meas_ribbon_scale_combo.setItemText(rc_idx, self._t("viewer_scale_custom"))

        self._thumbnails.retranslate_ui(self._lang)
        self._thumbs_dock.setWindowTitle(self._t("viewer_pages_title"))
        self._left_tabs.setTabText(0, self._t("viewer_pages_title"))
        self._left_tabs.setTabText(1, self._t("viewer_bookmarks_title"))
        self._bm_add_btn.setText(self._t("viewer_bookmark_add"))
        self._bm_del_btn.setText(self._t("viewer_bookmark_delete"))

        self._scale_group.setTitle(self._t("viewer_scale_group"))
        self._scale_preset_lbl.setText(self._t("viewer_scale_preset"))
        self._active_scale_lbl.setText(self._t("viewer_scale_active"))
        self._unit_lbl.setText(self._t("viewer_unit"))
        self._set_default_scale_btn.setText(self._t("viewer_scale_set_default"))
        self._new_meas_independent_cb.setText(self._t("viewer_meas_new_independent"))

        custom_idx = self._scale_combo.count() - 1
        if custom_idx >= 0 and self._scale_combo.itemData(custom_idx) is None:
            self._scale_combo.setItemText(custom_idx, self._t("viewer_scale_custom"))

        self._meas_cat_scale.setTitle(self._t("viewer_meas_cat_scale"))
        self._meas_cat_length.setTitle(self._t("viewer_meas_cat_length"))
        self._meas_cat_visual.setTitle(self._t("viewer_meas_cat_visual"))
        self._meas_unit_lbl.setText(self._t("viewer_unit"))
        self._meas_scale_lbl.setText(self._t("viewer_scale_preset"))
        meas_custom_idx = self._meas_scale_combo.count() - 1
        if meas_custom_idx >= 0 and self._meas_scale_combo.itemData(meas_custom_idx) is None:
            self._meas_scale_combo.setItemText(meas_custom_idx, self._t("viewer_scale_custom"))
        self._meas_exact_length_lbl.setText(self._t("viewer_meas_exact_length"))
        self._meas_apply_length_btn.setText(self._t("viewer_meas_apply_length"))
        self._meas_line_style_lbl.setText(self._t("viewer_meas_line_style"))
        line_style_keys = {
            LineStyle.SOLID: "viewer_line_solid",
            LineStyle.DASHED: "viewer_line_dashed",
            LineStyle.DOTTED: "viewer_line_dotted",
            LineStyle.WAVY: "viewer_line_wavy",
            LineStyle.DOUBLE: "viewer_line_double",
        }
        for i in range(self._meas_line_style_combo.count()):
            data = self._meas_line_style_combo.itemData(i)
            ls = data if isinstance(data, LineStyle) else LineStyle(data)
            self._meas_line_style_combo.setItemText(i, self._t(line_style_keys[ls]))
        self._meas_end_cap_lbl.setText(self._t("viewer_meas_end_cap"))
        for i, (_cap, ckey) in enumerate(_LINE_END_CAP_I18N):
            if i < self._meas_end_cap_combo.count():
                self._meas_end_cap_combo.setItemText(i, self._t(ckey))
        self._meas_color_lbl.setText(self._t("viewer_meas_line_color"))
        self._meas_color_btn.setText(self._t("viewer_choose_color"))
        self._meas_opacity_lbl.setText(self._t("viewer_meas_line_opacity"))
        self._meas_comment_lbl.setText(self._t("viewer_meas_comment"))
        self._meas_width_lbl.setText(self._t("viewer_meas_line_width"))
        self._meas_label_style_group.retranslate_ui(self._lang)
        self._update_grid_mode_button()
        self._meas_independent_cb.setText(self._t("viewer_meas_independent"))
        self._meas_ref_lbl.setText(self._t("viewer_meas_ref_length"))
        self._meas_apply_scale_btn.setText(self._t("viewer_meas_apply_scale"))

        self._annot_edit_group.setTitle(self._t("viewer_props_params"))
        self._annot_length_lbl.setText(self._t("viewer_annot_length"))
        self._annot_text_lbl.setText(self._t("viewer_annot_text"))
        self._annot_text_edit.setPlaceholderText(self._t("viewer_label_caption_placeholder"))
        self._annot_font_family_lbl.setText(self._t("viewer_annot_font_family"))
        self._annot_font_lbl.setText(self._t("viewer_annot_font_size"))
        self._annot_style_lbl.setText(self._t("viewer_annot_style"))
        self._annot_align_lbl.setText(self._t("viewer_annot_align"))
        align_keys = {
            TextAlign.LEFT: "viewer_align_left",
            TextAlign.CENTER: "viewer_align_center",
            TextAlign.RIGHT: "viewer_align_right",
            TextAlign.JUSTIFY: "viewer_align_justify",
        }
        for i in range(self._annot_align_combo.count()):
            data = self._annot_align_combo.itemData(i)
            ta = data if isinstance(data, TextAlign) else TextAlign(data)
            self._annot_align_combo.setItemText(i, self._t(align_keys[ta]))
        self._annot_text_color_lbl.setText(self._t("viewer_annot_text_color"))
        self._annot_text_color_btn.setText(self._t("viewer_choose_color"))
        self._annot_bg_color_lbl.setText(self._t("viewer_annot_bg_color"))
        self._annot_bg_color_btn.setText(self._t("viewer_choose_color"))
        self._annot_bg_opacity_lbl.setText(self._t("viewer_annot_bg_opacity"))
        self._annot_line_width_lbl.setText(self._t("viewer_annot_line_width"))
        self._annot_opacity_lbl.setText(self._t("viewer_annot_opacity"))
        self._annot_line_style_lbl.setText(self._t("viewer_meas_line_style"))
        for i in range(self._annot_line_style_combo.count()):
            data = self._annot_line_style_combo.itemData(i)
            ls = _coerce_enum(data, LineStyle, LineStyle.SOLID)
            self._annot_line_style_combo.setItemText(i, self._t(line_style_keys[ls]))
        self._annot_start_cap_lbl.setText(self._t("viewer_annot_start_cap"))
        self._annot_end_cap_lbl.setText(self._t("viewer_annot_end_cap"))
        for i, (_cap, ckey) in enumerate(_LINE_END_CAP_I18N):
            if i < self._annot_start_cap_combo.count():
                self._annot_start_cap_combo.setItemText(i, self._t(ckey))
            if i < self._annot_end_cap_combo.count():
                self._annot_end_cap_combo.setItemText(i, self._t(ckey))
        self._annot_rot_lbl.setText(self._t("viewer_annot_rotation"))
        self._annot_w_lbl.setText(self._t("viewer_annot_width"))
        self._annot_h_lbl.setText(self._t("viewer_annot_height"))
        self._annot_save_custom_btn.setText(self._t("viewer_annot_save_custom"))
        self._annot_label_style_group.retranslate_ui(self._lang)
        if self._editing_target is not None and self._editing_target[0] == "annotation":
            a_ent = self._session.get_annotation(self._editing_target[1])
            if a_ent is not None:
                is_t = a_ent.spec.kind in (
                    AnnotationKind.TEXT,
                    AnnotationKind.TYPEWRITER,
                    AnnotationKind.CALLOUT,
                )
                is_l = a_ent.spec.kind in (
                    AnnotationKind.ARROW,
                    AnnotationKind.LINE,
                    AnnotationKind.POLYLINE,
                )
                self._annot_text_lbl.setText(
                    self._t("viewer_label_caption" if is_l else "viewer_annot_text")
                )
                self._annot_text_color_lbl.setText(
                    self._t("viewer_annot_text_color" if is_t else "viewer_annot_line_color")
                )
        self._redact_edit_group.setTitle(self._t("viewer_props_params"))
        self._redact_overlay_lbl.setText(self._t("viewer_redact_overlay"))
        self._redact_fill_color_lbl.setText(self._t("viewer_redact_fill_color"))
        self._redact_fill_color_btn.setText(self._t("viewer_choose_color"))

        self._stamp_group.setTitle(self._t("viewer_stamp_group"))
        self._stamp_kind_lbl.setText(self._t("viewer_stamp_kind"))
        kind_labels = {
            StampKind.PRESET: "viewer_stamp_kind_preset",
            StampKind.TEXT: "viewer_stamp_kind_text",
            StampKind.IMAGE: "viewer_stamp_kind_image",
        }
        for i in range(self._stamp_kind_combo.count()):
            data = self._stamp_kind_combo.itemData(i)
            kv = data if isinstance(data, StampKind) else StampKind(data)
            self._stamp_kind_combo.setItemText(i, self._t(kind_labels[kv]))

        self._stamp_preset_lbl.setText(self._t("viewer_stamp_preset"))
        for i in range(self._stamp_preset_combo.count()):
            preset = self._stamp_preset_combo.itemData(i)
            pv = preset if isinstance(preset, StampPreset) else StampPreset(preset)
            self._stamp_preset_combo.setItemText(i, get_preset_stamp_text(pv, self._lang))

        self._stamp_text_lbl.setText(self._t("viewer_stamp_text"))
        self._stamp_text_edit.setPlaceholderText(self._t("viewer_stamp_text_placeholder"))
        self._stamp_image_lbl.setText(self._t("viewer_stamp_image"))
        self._stamp_image_browse_btn.setText(self._t("browse_file"))
        self._stamp_date_cb.setText(self._t("viewer_stamp_include_date"))
        self._stamp_signer_lbl.setText(self._t("viewer_stamp_signer"))
        self._stamp_signer_edit.setPlaceholderText(self._t("viewer_stamp_signer_placeholder"))
        self._stamp_size_lbl.setText(self._t("viewer_stamp_size"))
        self._stamp_rot_lbl.setText(self._t("viewer_stamp_rotation"))
        self._stamp_opacity_lbl.setText(self._t("viewer_stamp_opacity"))
        self._stamp_as_annot_cb.setText(self._t("viewer_stamp_as_annot"))
        self._stamp_from_sel_btn.setText(self._t("viewer_stamp_from_selection"))
        self._stamp_from_file_btn.setText(self._t("viewer_stamp_from_file"))
        self._stamp_manage_btn.setText(self._t("viewer_stamp_manage"))
        self._stamp_color_lbl.setText(self._t("viewer_stamp_color"))
        self._stamp_recolor_cb.setText(self._t("viewer_stamp_recolor"))
        self._stamp_replace_cb.setText(self._t("viewer_stamp_replace_color"))
        self._stamp_replace_from_lbl.setText(self._t("viewer_stamp_replace_from"))
        self._stamp_replace_to_lbl.setText(self._t("viewer_stamp_replace_to"))
        self._stamp_replace_tol_lbl.setText(self._t("viewer_stamp_replace_tol"))

        self._overlays_group.setTitle(self._t("viewer_overlays_group"))
        self._group_btn.setText(self._t("viewer_group_btn"))
        self._ungroup_btn.setText(self._t("viewer_ungroup_btn"))
        self._lock_btn.setText(self._t("viewer_lock_btn"))
        self._z_front_btn.setText(self._t("viewer_z_front"))
        self._z_up_btn.setText(self._t("viewer_z_forward"))
        self._z_down_btn.setText(self._t("viewer_z_backward"))
        self._z_back_btn.setText(self._t("viewer_z_back"))
        self._delete_overlay_btn.setText(self._t("viewer_delete_overlay"))
        self._clear_overlays_btn.setText(self._t("viewer_clear_overlays"))

        self._update_edit_mode_ui()
        if hasattr(self, "_dock_titlebars"):
            for tb in self._dock_titlebars:
                tb.retranslate_ui(self._lang)
        self._refresh_doc_info()
        self._refresh_overlays_list()
        self._update_action_states()

    def apply_theme(self, dark: bool) -> None:
        """Refresh canvas background and all SVG toolbar icons for light/dark theme."""
        self._dark_theme = bool(dark)
        self._canvas.set_theme(self._dark_theme)
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        dark = self._dark_theme
        self._open_btn.setIcon(get_icon("open", dark=dark, size=16))
        self._recent_btn.setIcon(get_icon("recent", dark=dark, size=16))
        self._save_btn.setIcon(get_icon("save", dark=dark, size=16))
        self._undo_btn.setIcon(get_icon("undo", dark=dark, size=16))
        self._redo_btn.setIcon(get_icon("redo", dark=dark, size=16))
        self._copy_btn.setIcon(get_icon("copy", dark=dark, size=15))
        self._paste_btn.setIcon(get_icon("paste", dark=dark, size=15))
        self._dup_btn.setIcon(get_icon("duplicate", dark=dark, size=15))
        self._send_to_btn.setIcon(get_icon("send_to", dark=dark, size=16))
        self._zoom_out_btn.setIcon(get_icon("zoom_out", dark=dark, size=16))
        self._zoom_in_btn.setIcon(get_icon("zoom_in", dark=dark, size=16))
        self._home_zoom_100_btn.setIcon(get_icon("zoom_100", dark=dark, size=16))
        self._fit_width_btn.setIcon(get_icon("fit_width", dark=dark, size=16))
        self._fit_page_btn.setIcon(get_icon("fit_page", dark=dark, size=16))
        self._home_rot_l_btn.setIcon(get_icon("rotate_left", dark=dark, size=16))
        self._home_rot_r_btn.setIcon(get_icon("rotate_right", dark=dark, size=16))
        self._toggle_thumbs_btn.setIcon(get_icon("pages_panel", dark=dark, size=18))
        self._toggle_props_btn.setIcon(get_icon("props_panel", dark=dark, size=18))
        self._reset_layout_btn.setIcon(get_icon("reset_layout", dark=dark, size=22))
        self._native_text_btn.setIcon(get_icon("native_text", dark=dark, size=24))
        self._native_objects_btn.setIcon(get_icon("native_objects", dark=dark, size=24))
        self._v_zoom_in_btn.setIcon(get_icon("zoom_in", dark=dark, size=22))
        self._v_zoom_out_btn.setIcon(get_icon("zoom_out", dark=dark, size=22))
        self._v_zoom_100_btn.setIcon(get_icon("zoom_100", dark=dark, size=22))
        self._v_fit_w_btn.setIcon(get_icon("fit_width", dark=dark, size=22))
        self._v_fit_p_btn.setIcon(get_icon("fit_page", dark=dark, size=22))
        self._v_rot_l_btn.setIcon(get_icon("rotate_left", dark=dark, size=22))
        self._v_rot_r_btn.setIcon(get_icon("rotate_right", dark=dark, size=22))
        self._v_thumbs_btn.setIcon(get_icon("pages_panel", dark=dark, size=22))
        self._v_props_btn.setIcon(get_icon("props_panel", dark=dark, size=22))
        self._v_objects_btn.setIcon(get_icon("objects_list", dark=dark, size=22))
        self._annot_underline_color_btn.setIcon(get_icon("underline_color", dark=dark, size=16))
        self._v_bookmarks_btn.setIcon(get_icon("bookmarks_panel", dark=dark, size=22))
        self._v_statusbar_btn.setIcon(get_icon("status_bar", dark=dark, size=22))
        self._fullscreen_btn.setIcon(get_icon("fullscreen", dark=dark, size=22))
        self._view_shortcuts_btn.setIcon(get_icon("shortcuts", dark=dark, size=22))
        self._flatten_item_comment_btn.setIcon(get_icon("flatten_item", dark=dark, size=22))
        self._flatten_item_measure_btn.setIcon(get_icon("flatten_item", dark=dark, size=22))
        self._first_page_btn.setIcon(get_icon("first_page", dark=dark, size=14))
        self._last_page_btn.setIcon(get_icon("last_page", dark=dark, size=14))
        self._status_zoom_out_btn.setIcon(get_icon("zoom_out", dark=dark, size=14))
        self._status_zoom_in_btn.setIcon(get_icon("zoom_in", dark=dark, size=14))
        self._grid_mode_btn.setIcon(get_icon("grid", dark=dark, size=18))
        self._new_doc_tab_btn.setIcon(get_icon("new_tab", dark=dark, size=16))
        self._shapes_btn.setIcon(get_icon("rect", dark=dark, size=18))
        self._custom_shapes_btn.setIcon(get_icon("custom_shape", dark=dark, size=18))
        self._shape_dim_btn.setIcon(get_icon("dim_shape", dark=dark, size=18))
        self._meas_shape_dim_btn.setIcon(get_icon("dim_shape", dark=dark, size=18))
        mode_icons = {
            ViewerMode.SELECT: "select",
            ViewerMode.PAN: "pan",
            ViewerMode.CALIBRATE: "calibrate",
            ViewerMode.DISTANCE: "distance",
            ViewerMode.POLYLINE: "polyline",
            ViewerMode.AREA: "area",
            ViewerMode.ANGLE: "angle",
            ViewerMode.STAMP: "stamp",
            ViewerMode.TEXT: "text",
            ViewerMode.TYPEWRITER: "typewriter",
            ViewerMode.CALLOUT: "callout",
            ViewerMode.ARROW: "arrow",
            ViewerMode.LINE: "line",
            ViewerMode.HIGHLIGHT: "highlight",
            ViewerMode.UNDERLINE: "underline",
            ViewerMode.STRIKETHROUGH: "strikethrough",
            ViewerMode.PENCIL: "pencil",
            ViewerMode.PEN: "pen",
            ViewerMode.FINELINER: "fineliner",
            ViewerMode.BRUSH: "brush",
            ViewerMode.CRAYON: "crayon",
            ViewerMode.WATERCOLOR: "watercolor",
            ViewerMode.MARKER: "marker",
            ViewerMode.SPRAY: "spray",
            ViewerMode.ERASER: "eraser",
            ViewerMode.POLYLINE_SHAPE: "polyline_shape",
            ViewerMode.POLYGON_FREE: "polygon",
            ViewerMode.CLOUD: "cloud",
            ViewerMode.NOTE: "note",
            ViewerMode.REDACT: "redact",
        }
        for mode, btn in self._mode_buttons.items():
            if mode in mode_icons:
                sz = 14 if mode in (ViewerMode.SELECT, ViewerMode.PAN) else (
                    22 if btn.property("ribbonLarge") else 18
                )
                btn.setIcon(get_icon(mode_icons[mode], dark=dark, size=sz))
        for mode, btn_list in self._synced_mode_buttons.items():
            if mode in mode_icons:
                for b in btn_list:
                    b.setIcon(get_icon(mode_icons[mode], dark=dark, size=14))
        for btn, icon_name, _tkey in self._synced_action_buttons:
            sz = (
                14
                if btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
                else 18
            )
            btn.setIcon(get_icon(icon_name, dark=dark, size=sz))
        for mode, qbtn in self._quick_mode_buttons.items():
            if mode in mode_icons:
                sz = 24 if qbtn.property("ribbonLarge") else 15
                qbtn.setIcon(get_icon(mode_icons[mode], dark=dark, size=sz))
        self._sync_brush_controls()
        if hasattr(self, "_dock_titlebars"):
            for tb in self._dock_titlebars:
                tb.set_theme(dark)

    def _rebuild_recent_menu(self) -> None:
        self._recent_menu.clear()
        recents = self._prefs.get_recent_files() if self._prefs is not None else []
        if not recents:
            empty = self._recent_menu.addAction(self._t("viewer_recent_empty"))
            empty.setEnabled(False)
            return
        for raw_path in recents:
            p = Path(raw_path)
            act = self._recent_menu.addAction(p.name)
            act.setToolTip(raw_path)
            act.triggered.connect(lambda _checked=False, target=p: self._open_recent_path(target))
        self._recent_menu.addSeparator()
        clr = self._recent_menu.addAction(self._t("viewer_recent_clear"))
        clr.triggered.connect(self._clear_recent_files)

    def _open_recent_path(self, path: Path) -> None:
        if not path.is_file():
            self._emit_error(self._t("viewer_recent_missing").format(path=str(path)))
            return
        try:
            self.open_document(path)
        except Exception as exc:
            self._emit_error(str(exc))

    def _clear_recent_files(self) -> None:
        if self._prefs is not None:
            self._prefs.clear_recent_files()

    def _rebuild_send_to_menu(self) -> None:
        self._send_to_menu.clear()
        if self._session.path is None:
            return
        src = self._session.path
        targets = (
            ("compress", "viewer_send_compress"),
            ("convert", "viewer_send_convert"),
            ("pages", "viewer_send_pages"),
            ("split", "viewer_send_split"),
            ("rotate", "viewer_send_rotate"),
            ("reorder", "viewer_send_reorder"),
            ("flatten", "viewer_send_flatten"),
            ("watermark", "viewer_send_watermark"),
        )
        for key, label_key in targets:
            act = self._send_to_menu.addAction(self._t(label_key))
            act.triggered.connect(
                lambda _checked=False, t=key, p=src: self.send_to_tool_requested.emit(t, p)
            )

    @property
    def ribbon_home_widget(self) -> QWidget:
        """Home (Główne) ribbon page widget for host window mounting."""
        return self._ribbon_home

    @property
    def ribbon_view_widget(self) -> QWidget:
        """View (Widok) ribbon page widget for host window mounting."""
        return self._ribbon_view

    @property
    def ribbon_comment_widget(self) -> QWidget:
        """Comment (Komentarze) ribbon page widget for host window mounting."""
        return self._ribbon_comment

    @property
    def ribbon_measure_widget(self) -> QWidget:
        """Measure (Pomiary) ribbon page widget for host window mounting."""
        return self._ribbon_measure

    @property
    def shape_library(self) -> CustomShapeLibrary:
        """Custom shape library backing this viewer tab."""
        return self._shape_library

    @property
    def stamp_library(self) -> CustomStampLibrary:
        """Custom stamp library backing this viewer tab."""
        return self._stamp_library

    def _rebuild_stamp_menu(self) -> None:
        menu = self._stamp_menu
        menu.clear()
        preset_header = menu.addAction(self._t("viewer_stamp_preset_section"))
        preset_header.setEnabled(False)
        for preset in StampPreset:
            act = menu.addAction(get_preset_stamp_text(preset, self._lang))
            act.triggered.connect(
                lambda _checked=False, p=preset: self._activate_preset_stamp(p)
            )

        menu.addSeparator()
        custom_header = menu.addAction(self._t("viewer_stamp_custom_section"))
        custom_header.setEnabled(False)
        custom_stamps = self._stamp_library.list_stamps()
        if not custom_stamps:
            empty = menu.addAction(self._t("viewer_stamp_custom_empty"))
            empty.setEnabled(False)
        else:
            for cs in custom_stamps:
                act = menu.addAction(cs.name)
                act.setIcon(get_icon("stamp", dark=self._dark_theme, size=16))
                act.triggered.connect(
                    lambda _checked=False, s=cs: self._activate_custom_stamp(s)
                )
            del_menu = menu.addMenu(self._t("viewer_stamp_delete_custom"))
            for cs in custom_stamps:
                d_act = del_menu.addAction(cs.name)
                d_act.triggered.connect(
                    lambda _checked=False, n=cs.name: self._delete_custom_stamp(n)
                )

        menu.addSeparator()
        has_sel = bool(self._active_selected_keys())
        act_sel = menu.addAction(self._t("viewer_stamp_from_selection"))
        act_sel.setIcon(get_icon("stamp", dark=self._dark_theme, size=16))
        self._set_enabled_with_reason(
            act_sel, has_sel, self._t("viewer_stamp_from_selection"), "reason_no_selection"
        )
        act_sel.triggered.connect(lambda: self.create_stamp_from_selection())

        act_file = menu.addAction(self._t("viewer_stamp_from_file"))
        act_file.setIcon(get_icon("folder", dark=self._dark_theme, size=16))
        act_file.triggered.connect(lambda: self.create_stamp_from_file())

        menu.addSeparator()
        act_mgr = menu.addAction(self._t("viewer_stamp_manage"))
        act_mgr.setIcon(get_icon("stamp", dark=self._dark_theme, size=16))
        act_mgr.triggered.connect(self.open_stamp_manager)

    def open_stamp_manager(self) -> None:
        """Open the PDF-XChange-style Stamp Manager & Builder dialog."""
        def _place_spec(spec: StampSpec) -> None:
            page_item = self._canvas.page_item
            cx, cy = 200.0, 200.0
            if page_item is not None:
                c = page_item.boundingRect().center()
                cx, cy = float(c.x()), float(c.y())
            placed = replace(
                spec,
                placement=replace(
                    spec.placement,
                    page_number=self._current_page_index + 1,
                    x=cx - spec.placement.width * 0.5,
                    y=cy - spec.placement.height * 0.5,
                ),
            )
            uid = self.add_stamp(placed)
            self._canvas.select_overlays([("stamp", uid)])

        dlg = StampManagerDialog(
            self._stamp_library,
            self._lang,
            has_selection=bool(self._active_selected_keys()),
            on_create_from_selection=self.create_stamp_from_selection,
            on_activate_preset=self._activate_preset_stamp,
            on_activate_custom=self._activate_custom_stamp,
            on_place_spec=_place_spec,
            parent=self,
        )
        dlg.exec()

    def _activate_preset_stamp(self, preset: StampPreset) -> None:
        self._syncing_controls = True
        try:
            k_idx = self._stamp_kind_combo.findData(StampKind.PRESET)
            if k_idx >= 0:
                self._stamp_kind_combo.setCurrentIndex(k_idx)
            p_idx = self._stamp_preset_combo.findData(preset)
            if p_idx >= 0:
                self._stamp_preset_combo.setCurrentIndex(p_idx)
            self._update_stamp_kind_ui()
        finally:
            self._syncing_controls = False
        self.set_mode(ViewerMode.STAMP)

    def _activate_custom_stamp(self, stamp_def: CustomStampDefinition) -> None:
        self._syncing_controls = True
        try:
            k_idx = self._stamp_kind_combo.findData(StampKind.IMAGE)
            if k_idx >= 0:
                self._stamp_kind_combo.setCurrentIndex(k_idx)
            self._stamp_image_edit.setText(str(stamp_def.image_path))
            self._stamp_width_spin.setValue(stamp_def.default_width_pt)
            self._stamp_height_spin.setValue(stamp_def.default_height_pt)
            self._update_stamp_kind_ui()
        finally:
            self._syncing_controls = False
        self.set_mode(ViewerMode.STAMP)

    def _delete_custom_stamp(self, name: str) -> None:
        self._stamp_library.delete_stamp(name)
        self._rebuild_stamp_menu()

    def create_stamp_from_selection(
        self, name: str | None = None
    ) -> CustomStampDefinition | None:
        """Render currently selected overlay item(s) to transparent PNG and save as a stamp."""
        keys = self._active_selected_keys()
        if not keys:
            return None
        items = [
            it
            for kind, uid in keys
            if (it := self._canvas._get_overlay_item(kind, uid)) is not None
        ]
        if not items:
            return None

        union_rect = QRectF()
        for it in items:
            fn = getattr(it, "scene_content_rect", None)
            r = fn() if callable(fn) else it.sceneBoundingRect()
            union_rect = r if union_rect.isNull() else union_rect.united(r)
        union_rect = union_rect.adjusted(-4.0, -4.0, 4.0, 4.0)
        if union_rect.width() <= 1.0 or union_rect.height() <= 1.0:
            return None

        if name is None:
            chosen, ok = QInputDialog.getText(
                self,
                self._t("viewer_stamp_prompt_title"),
                self._t("viewer_stamp_prompt_label"),
            )
            if not ok or not chosen.strip():
                return None
            name = chosen.strip()

        max_side = max(1.0, union_rect.width(), union_rect.height())
        scale = min(240.0 / 72.0, 2000.0 / max_side)
        img_w = max(8, round(union_rect.width() * scale))
        img_h = max(8, round(union_rect.height() * scale))
        img = QImage(img_w, img_h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)

        items_sorted = sorted(items, key=lambda obj: obj.zValue())
        prev_selected = {it: it.isSelected() for it in items_sorted}
        prev_sync = self._canvas._syncing_selection
        self._canvas._syncing_selection = True
        try:
            for it in items_sorted:
                it.setSelected(False)
            painter = QPainter(img)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            try:
                painter.scale(scale, scale)
                painter.translate(-union_rect.left(), -union_rect.top())
                opt = QStyleOptionGraphicsItem()
                for it in items_sorted:
                    painter.save()
                    painter.setTransform(it.sceneTransform(), combine=True)
                    it.paint(painter, opt, None)
                    painter.restore()
            finally:
                painter.end()
        finally:
            for it, was_sel in prev_selected.items():
                it.setSelected(was_sel)
            self._canvas._syncing_selection = prev_sync

        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        png_bytes = bytes(buf.data())
        if not png_bytes:
            return None

        definition = self._stamp_library.save_stamp_from_png_bytes(
            name,
            png_bytes,
            default_width_pt=union_rect.width(),
            default_height_pt=union_rect.height(),
        )
        self._rebuild_stamp_menu()
        self._activate_custom_stamp(definition)
        return definition

    def create_stamp_from_file(
        self,
        file_path: Path | None = None,
        name: str | None = None,
    ) -> CustomStampDefinition | None:
        """Import a local raster/SVG image file into the custom stamp library and activate it."""
        if file_path is None:
            chosen_path, _ = QFileDialog.getOpenFileName(
                self, self._t("dialog_open_images"), "", self._t("filter_stamp_images")
            )
            if not chosen_path:
                return None
            file_path = Path(chosen_path)

        if name is None:
            chosen_name, ok = QInputDialog.getText(
                self,
                self._t("viewer_stamp_prompt_title"),
                self._t("viewer_stamp_prompt_label"),
                text=file_path.stem,
            )
            if not ok or not chosen_name.strip():
                return None
            name = chosen_name.strip()

        try:
            definition = self._stamp_library.save_stamp_from_file(name, file_path)
        except Exception as exc:
            self._emit_error(str(exc))
            return None

        self._rebuild_stamp_menu()
        self._activate_custom_stamp(definition)
        return definition

    def _rebuild_shapes_menu(self) -> None:
        self._shapes_menu.clear()
        dark = self._dark_theme
        for label_key, icon_name, mode, sides in (
            ("shape_rect", "rect", ViewerMode.RECT, 0),
            ("shape_square", "square", ViewerMode.SQUARE, 0),
            ("shape_ellipse", "ellipse", ViewerMode.ELLIPSE, 0),
            ("shape_circle", "circle", ViewerMode.CIRCLE, 0),
            ("shape_triangle", "polygon", ViewerMode.REGULAR_POLYGON, 3),
            ("shape_pentagon", "polygon", ViewerMode.REGULAR_POLYGON, 5),
            ("shape_hexagon", "polygon", ViewerMode.REGULAR_POLYGON, 6),
            ("shape_octagon", "polygon", ViewerMode.REGULAR_POLYGON, 8),
        ):
            act = self._shapes_menu.addAction(
                get_icon(icon_name, dark=dark, size=16), self._t(label_key)
            )
            act.triggered.connect(
                lambda _checked=False, m=mode, n=sides: self._activate_shape_mode(m, n)
            )
        self._shapes_menu.addSeparator()
        n_act = self._shapes_menu.addAction(self._t("shape_polygon"))
        n_act.triggered.connect(self._prompt_custom_ngon_mode)

    def _activate_shape_mode(self, mode: ViewerMode, sides: int = 0) -> None:
        if sides >= 3:
            self._canvas.set_regular_polygon_sides(sides)
        self.set_mode(mode)

    def _prompt_custom_ngon_mode(self) -> None:
        sides, ok = QInputDialog.getInt(
            self,
            self._t("shape_polygon"),
            self._t("shape_dlg_sides"),
            5,
            3,
            24,
            1,
        )
        if ok:
            self._activate_shape_mode(ViewerMode.REGULAR_POLYGON, sides)

    def _rebuild_custom_shapes_menu(self) -> None:
        self._custom_shapes_menu.clear()
        shapes = self._shape_library.list_shapes()
        if not shapes:
            empty = self._custom_shapes_menu.addAction(self._t("viewer_shape_custom_empty"))
            empty.setEnabled(False)
        else:
            for cs in shapes:
                act = self._custom_shapes_menu.addAction(cs.name)
                act.triggered.connect(
                    lambda _checked=False, s=cs: self._activate_custom_shape_mode(s)
                )
        self._custom_shapes_menu.addSeparator()
        save_act = self._custom_shapes_menu.addAction(self._t("viewer_shape_save_custom"))
        save_act.triggered.connect(self.save_selected_as_custom_shape)

    def _activate_custom_shape_mode(self, shape: CustomShapeDefinition) -> None:
        self._canvas.set_active_custom_shape(shape)
        self.set_mode(ViewerMode.CUSTOM_SHAPE)

    def save_selected_as_custom_shape(
        self, name: str | None = None
    ) -> CustomShapeDefinition | None:
        """Save the currently selected shape/polygon/polyline into the custom shape library."""
        keys = self._active_selected_keys()
        ann_key = next((k for k in keys if k[0] == "annotation"), None)
        if ann_key is None:
            return None
        entry = self._session.get_annotation(ann_key[1])
        if entry is None:
            return None
        s = entry.spec
        if len(s.points) >= 2:
            raw_pts = s.points
            closed = s.kind not in (
                AnnotationKind.POLYLINE,
                AnnotationKind.LINE,
                AnnotationKind.PENCIL,
            )
        elif s.kind is AnnotationKind.RECT:
            raw_pts = rect_box_corners(s.x, s.y, s.width, s.height, s.rotation)
            closed = True
        elif s.kind is AnnotationKind.POLYGON and s.sides >= 3:
            raw_pts = regular_polygon_points(
                s.x + s.width * 0.5, s.y + s.height * 0.5, s.width * 0.5, s.height * 0.5, s.sides
            )
            closed = True
        else:
            return None

        if name is None:
            chosen, ok = QInputDialog.getText(
                self,
                self._t("viewer_shape_prompt_title"),
                self._t("viewer_shape_prompt_label"),
            )
            if not ok or not chosen.strip():
                return None
            name = chosen.strip()

        norm = normalize_custom_shape_points(raw_pts)
        xs = [p.x for p in raw_pts]
        ys = [p.y for p in raw_pts]
        definition = CustomShapeDefinition(
            name=name.strip(),
            norm_points=norm,
            closed=closed,
            default_width_pt=max(16.0, max(xs) - min(xs)),
            default_height_pt=max(16.0, max(ys) - min(ys)),
        )
        self._shape_library.save_shape(definition)
        return definition

    def open_exact_shape_dialog(self) -> int | None:
        """Open the exact-dimension shape dialog and place the shape at page center."""
        if self._session.page_count == 0:
            return None
        dlg = ExactShapeDialog(
            calibration=self._session.default_calibration,
            default_unit=self._session.unit,
            custom_shapes=self._shape_library.list_shapes(),
            lang=self._lang,
            parent=self,
        )
        if dlg.exec() != ExactShapeDialog.DialogCode.Accepted:
            return None
        kind_key, w_pt, h_pt, sides, custom_name = dlg.selected_shape_params()
        return self.insert_shape_by_params(kind_key, w_pt, h_pt, sides, custom_name)

    def insert_shape_by_params(
        self,
        kind_key: str,
        width_pt: float,
        height_pt: float,
        sides: int = 0,
        custom_shape_name: str | None = None,
    ) -> int:
        """Insert a shape centered on the current page from exact PDF-point dimensions."""
        page = self._session.get_pymupdf_page(self._current_page_index)
        x0 = max(4.0, float(page.rect.width) * 0.5 - width_pt * 0.5)
        y0 = max(4.0, float(page.rect.height) * 0.5 - height_pt * 0.5)
        page_num = self._current_page_index + 1

        if kind_key in ("rect", "square"):
            spec = AnnotationSpec(
                page_number=page_num,
                kind=AnnotationKind.RECT,
                x=x0, y=y0, width=width_pt, height=height_pt,
                color=(0.12, 0.35, 0.85), fill_color=(0.25, 0.55, 0.95), bg_opacity=0.12,
            )
        elif kind_key in ("ellipse", "circle"):
            spec = AnnotationSpec(
                page_number=page_num,
                kind=AnnotationKind.ELLIPSE,
                x=x0, y=y0, width=width_pt, height=height_pt,
                color=(0.12, 0.35, 0.85), fill_color=(0.25, 0.55, 0.95), bg_opacity=0.12,
            )
        elif kind_key == "polygon":
            n = max(3, int(sides or 5))
            pts = regular_polygon_points(
                x0 + width_pt * 0.5, y0 + height_pt * 0.5, width_pt * 0.5, height_pt * 0.5, n
            )
            spec = AnnotationSpec(
                page_number=page_num,
                kind=AnnotationKind.POLYGON,
                x=x0, y=y0, width=width_pt, height=height_pt,
                points=pts, sides=n,
                color=(0.12, 0.35, 0.85), fill_color=(0.25, 0.55, 0.95), bg_opacity=0.12,
            )
        elif kind_key == "cloud":
            spec = AnnotationSpec(
                page_number=page_num,
                kind=AnnotationKind.CLOUD,
                x=x0, y=y0, width=width_pt, height=height_pt,
                color=(0.85, 0.12, 0.12), bg_opacity=0.0,
            )
        elif kind_key == "custom" and custom_shape_name:
            cs = self._shape_library.get_shape(custom_shape_name)
            if cs is None:
                raise InvalidInputError(f"Custom shape not found: {custom_shape_name}")
            pts = instantiate_custom_shape_points(cs.norm_points, x0, y0, width_pt, height_pt)
            spec = AnnotationSpec(
                page_number=page_num,
                kind=AnnotationKind.POLYGON if cs.closed else AnnotationKind.POLYLINE,
                x=x0, y=y0, width=width_pt, height=height_pt,
                points=pts, custom_shape_name=cs.name,
                color=(0.12, 0.35, 0.85), fill_color=(0.25, 0.55, 0.95), bg_opacity=0.12,
            )
        else:
            spec = AnnotationSpec(
                page_number=page_num,
                kind=AnnotationKind.RECT,
                x=x0, y=y0, width=width_pt, height=height_pt,
            )

        uid = self.add_annotation(spec)
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlay("annotation", uid)
        return uid

    def _on_ribbon_scale_preset_changed(self, _index: int) -> None:
        if self._syncing_controls:
            return
        data = self._meas_ribbon_scale_combo.currentData()
        if isinstance(data, (int, float)):
            cal = ScaleCalibration.from_ratio(float(data))
            self.set_default_file_scale(cal, update_existing=True)

    def _on_ribbon_unit_changed(self, _index: int) -> None:
        if self._syncing_controls:
            return
        unit = _coerce_enum(
            self._meas_ribbon_unit_combo.currentData(), MeasureUnit, self._session.unit
        )
        idx = self._unit_combo.findData(unit)
        if idx >= 0:
            self._unit_combo.setCurrentIndex(idx)

    def _persist_tool_styles(self) -> None:
        if self._prefs is not None:
            self._prefs.set_tool_styles(self._canvas.get_tool_styles())

    def save_workspace_state(self) -> bytes:
        """Serialize the embedded dock workspace layout."""
        return bytes(self._workspace.saveState())

    def restore_workspace_state(self, data: bytes) -> bool:
        """Restore a previously saved embedded dock workspace layout safely."""
        if not data:
            return False
        ok = bool(self._workspace.restoreState(data))
        # Guard against stale floating/collapsed ghost docks from older layouts
        for dock, inner in (
            (self._objects_dock, self._objects_panel),
            (self._props_dock, self._properties_panel),
            (self._thumbs_dock, self._left_tabs),
        ):
            if dock.isVisible() and (dock.width() < 90 or dock.height() < 60):
                dock.setVisible(False)
            inner.setVisible(dock.isVisible())
        for btn, visible in (
            (self._toggle_thumbs_btn, self._thumbs_dock.isVisible()),
            (self._v_thumbs_btn, self._thumbs_dock.isVisible()),
            (self._toggle_props_btn, self._props_dock.isVisible()),
            (self._v_props_btn, self._props_dock.isVisible()),
            (self._v_objects_btn, self._objects_dock.isVisible()),
        ):
            btn.blockSignals(True)
            btn.setChecked(visible)
            btn.blockSignals(False)
        return ok

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def thumbs_dock(self) -> QDockWidget:
        return self._thumbs_dock

    @property
    def props_dock(self) -> QDockWidget:
        return self._props_dock

    @property
    def undo_stack(self) -> QUndoStack:
        return self._undo_stack

    @property
    def session(self) -> DocumentSession:
        return self._session

    @property
    def document_path(self) -> Path | None:
        return self._session.path

    @property
    def page_count(self) -> int:
        return self._session.page_count

    @property
    def current_page_index(self) -> int:
        return self._current_page_index

    @property
    def calibration(self) -> ScaleCalibration:
        return self._session.default_calibration

    @property
    def unit(self) -> MeasureUnit:
        return self._session.unit

    @property
    def measurements(self) -> tuple[MeasurementSpec, ...]:
        return tuple(item.spec for item in self._session.all_measurements())

    @property
    def stamps(self) -> tuple[StampSpec, ...]:
        return tuple(item.spec for item in self._session.all_stamps())

    @property
    def annotations(self) -> tuple[AnnotationSpec, ...]:
        return tuple(item.spec for item in self._session.all_annotations())

    @property
    def redactions(self) -> tuple[RedactionBox, ...]:
        return tuple(item.spec for item in self._session.all_redactions())

    @property
    def open_document_count(self) -> int:
        """Number of open PDF document tabs currently holding a loaded file."""
        return sum(1 for st in self._doc_tabs if st.session.path is not None)

    def _sync_doc_tab_bar_labels(self) -> None:
        self._syncing_doc_tabs = True
        try:
            while self._doc_tab_bar.count() < len(self._doc_tabs):
                self._doc_tab_bar.addTab("")
            while self._doc_tab_bar.count() > len(self._doc_tabs):
                self._doc_tab_bar.removeTab(self._doc_tab_bar.count() - 1)
            for idx, st in enumerate(self._doc_tabs):
                if st.session.path is not None:
                    label = st.session.path.name + (" *" if st.session.is_dirty else "")
                else:
                    label = self._t("viewer_no_document")
                self._doc_tab_bar.setTabText(idx, label)
            if 0 <= self._active_doc_idx < self._doc_tab_bar.count():
                self._doc_tab_bar.setCurrentIndex(self._active_doc_idx)
        finally:
            self._syncing_doc_tabs = False

    def _save_active_tab_state(self) -> None:
        if 0 <= self._active_doc_idx < len(self._doc_tabs):
            st = self._doc_tabs[self._active_doc_idx]
            st.current_page_index = self._current_page_index
            st.zoom_factor = self._canvas.zoom_factor
            st.editing_target = self._editing_target

    def _bind_active_tab_state(self, index: int) -> None:
        self._active_doc_idx = index
        st = self._doc_tabs[index]
        self._session = st.session
        self._undo_stack = st.undo_stack
        self._current_page_index = st.current_page_index
        self._editing_target = st.editing_target
        self._on_undo_stack_state_changed(self._undo_stack)

    def dirty_documents(
        self, tab_indices: Sequence[int] | None = None
    ) -> list[tuple[int, str]]:
        """Return ``[(tab_index, display_name)]`` for open tabs with unsaved edits."""
        indices = (
            range(len(self._doc_tabs))
            if tab_indices is None
            else [i for i in tab_indices if 0 <= i < len(self._doc_tabs)]
        )
        dirty: list[tuple[int, str]] = []
        for idx in indices:
            st = self._doc_tabs[idx]
            if st.session.path is not None and st.session.is_dirty:
                dirty.append((idx, st.session.path.name))
        return dirty

    def _prompt_unsaved_dialog(self, dirty_names: Sequence[str]) -> str:
        """Show 3-button unsaved-changes dialog and return save/discard/cancel."""
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setWindowTitle(self._t("unsaved_title"))
        if len(dirty_names) == 1:
            msg.setText(self._t("unsaved_single_msg").format(name=dirty_names[0]))
        else:
            bullets = "\n".join(f"• {name}" for name in dirty_names)
            msg.setText(self._t("unsaved_multi_msg").format(names=bullets))

        save_btn = msg.addButton(
            self._t("unsaved_btn_save"), QMessageBox.ButtonRole.AcceptRole
        )
        discard_btn = msg.addButton(
            self._t("unsaved_btn_discard"), QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = msg.addButton(
            self._t("unsaved_btn_cancel"), QMessageBox.ButtonRole.RejectRole
        )
        msg.setDefaultButton(save_btn)
        msg.setEscapeButton(cancel_btn)
        msg.exec()
        clicked = msg.clickedButton()
        if clicked is save_btn:
            return "save"
        if clicked is discard_btn:
            return "discard"
        return "cancel"

    def _save_document_interactive(self, tab_index: int) -> bool:
        """Run synchronous Save As flow for ``tab_index``; return True only if saved."""
        if tab_index < 0 or tab_index >= len(self._doc_tabs):
            return False
        if tab_index != self._active_doc_idx:
            self.switch_document_tab(tab_index)
        st = self._doc_tabs[tab_index]
        if st.session.path is None:
            return True
        suggested = str(st.session.path.with_name(f"{st.session.path.stem}_edited.pdf"))
        path, _ = QFileDialog.getSaveFileName(
            self, self._t("dialog_save_pdf"), suggested, self._t("filter_pdf")
        )
        if not path:
            return False
        try:
            res = st.session.save_copy(
                Path(path),
                flatten=self._flatten_save_cb.isChecked(),
                allow_overwrite=True,
            )
        except Exception as exc:
            self._emit_error(str(exc))
            return False
        st.session._is_dirty = False
        self._update_save_button_label()
        self._refresh_doc_info()
        if self._on_result is not None:
            self._on_result(res)
        return True

    def confirm_unsaved_changes(
        self, tab_indices: Sequence[int] | None = None
    ) -> bool:
        """Prompt before closing dirty document(s); return True when safe to proceed."""
        dirty = self.dirty_documents(tab_indices)
        if not dirty:
            return True
        choice = self._prompt_unsaved_dialog([name for _idx, name in dirty])
        if choice == "discard":
            return True
        if choice != "save":
            return False
        return all(self._save_document_interactive(idx) for idx, _name in dirty)

    def switch_document_tab(self, index: int) -> None:
        """Switch the active editor workspace to document tab ``index``."""
        if self._syncing_doc_tabs:
            return
        if index < 0 or index >= len(self._doc_tabs) or index == self._active_doc_idx:
            return
        self._save_active_tab_state()
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._bookmarks_list.clear()
        self._overlays_list.clear()
        self._bind_active_tab_state(index)
        st = self._doc_tabs[index]
        if self._session.page_count > 0:
            self._sync_scale_controls(self._session.default_calibration)
            self._canvas.set_calibration(self._session.default_calibration)
            self._canvas.set_unit(self._session.unit)
            self._refresh_thumbnails()
            self._refresh_bookmarks_list()
            self._load_current_page()
            self._canvas.set_zoom(st.zoom_factor)
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        self._sync_doc_tab_bar_labels()

    def close_tab(self, index: int, *, prompt: bool = True) -> bool:
        """Close document tab ``index`` cleanly, prompting if unsaved edits exist."""
        if index < 0 or index >= len(self._doc_tabs):
            return False
        if prompt and not self.confirm_unsaved_changes([index]):
            return False
        st = self._doc_tabs[index]
        st.session.close()
        st.undo_stack.clear()
        if len(self._doc_tabs) == 1:
            st.current_page_index = 0
            st.zoom_factor = 1.0
            st.editing_target = None
            self._canvas.clear_page()
            self._thumbnails.clear()
            self._bookmarks_list.clear()
            self._overlays_list.clear()
            self._current_page_index = 0
            self._editing_target = None
            self._update_doc_controls()
            self._update_edit_mode_ui()
            self._refresh_doc_info()
            self._sync_doc_tab_bar_labels()
            self._on_undo_stack_state_changed(self._undo_stack)
            return True
        self._doc_tabs.pop(index)
        new_idx = min(self._active_doc_idx, len(self._doc_tabs) - 1)
        if index < self._active_doc_idx:
            new_idx = max(0, self._active_doc_idx - 1)
        self._active_doc_idx = -1
        self._sync_doc_tab_bar_labels()
        self.switch_document_tab(new_idx)
        return True

    def open_document(
        self,
        path: Path | str,
        password: str | None = None,
        *,
        new_tab: bool = True,
    ) -> int:
        target = Path(path)
        resolved = target.resolve()
        # Focus existing tab if this exact PDF is already open
        for idx, st in enumerate(self._doc_tabs):
            if st.session.path is not None and st.session.path == resolved:
                self.switch_document_tab(idx)
                return st.session.page_count

        if new_tab and self._session.path is not None:
            self._save_active_tab_state()
            fresh_stack = QUndoStack(self)
            self._wire_undo_stack(fresh_stack)
            fresh = _DocTabState(session=DocumentSession(), undo_stack=fresh_stack)
            self._doc_tabs.append(fresh)
            self._bind_active_tab_state(len(self._doc_tabs) - 1)

        self._canvas.clear_page()
        self._thumbnails.clear()
        self._bookmarks_list.clear()
        self._tile_cache.clear()
        self._undo_stack.clear()
        self._editing_target = None

        self._session.open(target, password=password)
        self._current_page_index = 0
        self._sync_scale_controls(self._session.default_calibration)
        self._canvas.set_calibration(self._session.default_calibration)
        self._canvas.set_unit(self._session.unit)

        self._refresh_thumbnails()
        self._refresh_bookmarks_list()
        self._load_current_page()
        self._canvas.fit_page()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_doc_info()
        self._refresh_overlays_list()
        self._sync_doc_tab_bar_labels()
        if self._prefs is not None:
            self._prefs.add_recent_file(target)
        self.document_opened.emit(target)
        return self._session.page_count

    def close_document(self) -> None:
        evict_async_pdf_cache(self._doc_key())
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._bookmarks_list.clear()
        self._overlays_list.clear()
        self._tile_cache.clear()
        self._undo_stack.clear()
        self._session.close()
        self._current_page_index = 0
        self._editing_target = None
        self.clear_detected_native_objects()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_doc_info()
        self._sync_doc_tab_bar_labels()
        self._on_undo_stack_state_changed(self._undo_stack)

    def close_all_documents(self, *, prompt: bool = False) -> bool:
        """Close every open document tab cleanly (non-prompting by default for tests)."""
        if prompt and not self.confirm_unsaved_changes():
            return False
        self._canvas.shutdown_renderer()
        for st in self._doc_tabs:
            if st.session.path is not None:
                evict_async_pdf_cache(str(st.session.path))
            st.session.close()
            st.undo_stack.clear()
        fresh_stack = QUndoStack(self)
        self._wire_undo_stack(fresh_stack)
        self._doc_tabs = [_DocTabState(session=DocumentSession(), undo_stack=fresh_stack)]
        self._bind_active_tab_state(0)
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._bookmarks_list.clear()
        self._overlays_list.clear()
        self._tile_cache.clear()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_doc_info()
        self._sync_doc_tab_bar_labels()
        return True

    def _sync_brush_controls(self) -> None:
        if not hasattr(self, "_brush_size_spin"):
            return
        st = self._canvas.get_paint_style()
        color_rgb = st["color"]  # type: ignore[assignment]
        if hasattr(self, "_brush_dual_color"):
            self._brush_dual_color.set_active_color(
                (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]))  # type: ignore[index]
            )
        self._brush_size_spin.blockSignals(True)
        self._brush_size_spin.setValue(max(0.2, float(st["width"])))  # type: ignore[arg-type]
        self._brush_size_spin.blockSignals(False)
        self._brush_opacity_spin.blockSignals(True)
        self._brush_opacity_spin.setValue(round(float(st["opacity"]) * 100))  # type: ignore[arg-type]
        self._brush_opacity_spin.blockSignals(False)

    def _on_brush_dual_color_changed(self, rgb: object) -> None:
        if isinstance(rgb, tuple) and len(rgb) == 3:
            self._canvas.set_paint_style(color=(float(rgb[0]), float(rgb[1]), float(rgb[2])))

    def _on_recent_color_picked(self, rgb: object) -> None:
        if isinstance(rgb, tuple) and len(rgb) == 3:
            col = (float(rgb[0]), float(rgb[1]), float(rgb[2]))
            if hasattr(self, "_brush_dual_color"):
                self._brush_dual_color.set_active_color(col)
            self._canvas.set_paint_style(color=col)

    def _on_pick_brush_color(self) -> None:
        if hasattr(self, "_brush_dual_color"):
            self._brush_dual_color._open_active_menu()
            return
        st = self._canvas.get_paint_style()
        r, g, b = (round(float(c) * 255) for c in st["color"])  # type: ignore[index]
        chosen = QColorDialog.getColor(QColor(r, g, b), self)
        if chosen.isValid():
            self._canvas.set_paint_style(
                color=(chosen.redF(), chosen.greenF(), chosen.blueF())
            )
            self._sync_brush_controls()

    def _on_brush_controls_changed(self, *_args: object) -> None:
        self._canvas.set_paint_style(
            width=float(self._brush_size_spin.value()),
            opacity=self._brush_opacity_spin.value() / 100.0,
        )

    def _on_paint_layer_changed(self, png_bytes: object) -> None:
        if self._session.page_count == 0:
            return
        data = png_bytes if isinstance(png_bytes, bytes) else None
        before = self._session.capture_snapshot()
        page_uid = self._session.page_uid_at(self._current_page_index)
        self._session.set_paint_layer(page_uid, data)
        self._push_snapshot(before, "Freehand paint")
        self._update_save_button_label()
        self._sync_doc_tab_bar_labels()
        self._refresh_doc_info()

    def _on_paint_strokes_changed(self, strokes: object, png_bytes: object) -> None:
        if self._session.page_count == 0:
            return
        stroke_list = list(strokes) if isinstance(strokes, (list, tuple)) else []
        data = png_bytes if isinstance(png_bytes, bytes) else None
        before = self._session.capture_snapshot()
        page_uid = self._session.page_uid_at(self._current_page_index)
        self._session.set_paint_strokes(page_uid, stroke_list, rendered_png=data)
        self._push_snapshot(before, "Freehand paint")
        self._update_save_button_label()
        self._sync_doc_tab_bar_labels()
        self._refresh_doc_info()

    def _on_thumbs_dock_location_changed(self, area: Qt.DockWidgetArea) -> None:
        horizontal = area in (
            Qt.DockWidgetArea.TopDockWidgetArea,
            Qt.DockWidgetArea.BottomDockWidgetArea,
        )
        self._thumbnails.set_horizontal_mode(horizontal)
        if horizontal:
            QTimer.singleShot(
                0,
                lambda: self._workspace.resizeDocks(
                    [self._thumbs_dock], [200], Qt.Orientation.Vertical
                ),
            )
        elif area in (
            Qt.DockWidgetArea.LeftDockWidgetArea,
            Qt.DockWidgetArea.RightDockWidgetArea,
        ):
            QTimer.singleShot(
                0,
                lambda: self._workspace.resizeDocks(
                    [self._thumbs_dock], [210], Qt.Orientation.Horizontal
                ),
            )

    def _on_props_dock_location_changed(self, area: Qt.DockWidgetArea) -> None:
        if area in (
            Qt.DockWidgetArea.TopDockWidgetArea,
            Qt.DockWidgetArea.BottomDockWidgetArea,
        ):
            QTimer.singleShot(
                0,
                lambda: self._workspace.resizeDocks(
                    [self._props_dock], [240], Qt.Orientation.Vertical
                ),
            )
        elif area in (
            Qt.DockWidgetArea.LeftDockWidgetArea,
            Qt.DockWidgetArea.RightDockWidgetArea,
        ):
            QTimer.singleShot(
                0,
                lambda: self._workspace.resizeDocks(
                    [self._props_dock], [310], Qt.Orientation.Horizontal
                ),
            )

    def _on_thumbs_dock_toggled(self, checked: bool) -> None:
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._left_tabs.setVisible(checked)
            self._toggle_thumbs_btn.blockSignals(True)
            self._toggle_thumbs_btn.setChecked(checked)
            self._toggle_thumbs_btn.blockSignals(False)
        finally:
            self._syncing_docks = False

    def _on_props_dock_toggled(self, checked: bool) -> None:
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._properties_panel.setVisible(checked)
            self._toggle_props_btn.blockSignals(True)
            self._toggle_props_btn.setChecked(checked)
            self._toggle_props_btn.blockSignals(False)
        finally:
            self._syncing_docks = False

    def _on_dock_top_level_changed(self, dock: QDockWidget, floating: bool) -> None:
        if not floating:
            return
        pref = getattr(dock, "_preferred_float_size", QSize(320, 480))
        target_w = pref.width()
        target_h = pref.height()

        def _center_float() -> None:
            if not dock.isFloating():
                return
            dock.resize(target_w, target_h)
            cursor = QCursor.pos()
            dock.move(cursor.x() - target_w // 2, max(0, cursor.y() - 14))

        _center_float()
        QTimer.singleShot(0, _center_float)

    def _ensure_dock_reachable(
        self,
        dock: QDockWidget,
        default_area: Qt.DockWidgetArea,
        default_width: int,
    ) -> None:
        if dock.isFloating():
            geo = dock.frameGeometry()
            screens = QApplication.screens()
            on_screen = False
            for scr in screens:
                inter = scr.availableGeometry().intersected(geo)
                if inter.width() >= 40 and inter.height() >= 40:
                    on_screen = True
                    break
            if not on_screen or dock.width() < 120 or dock.height() < 80:
                dock.setFloating(False)
                self._workspace.addDockWidget(default_area, dock)
                self._workspace.resizeDocks([dock], [default_width], Qt.Orientation.Horizontal)
        elif dock.width() < 80 or dock.height() < 60:
            self._workspace.resizeDocks([dock], [default_width], Qt.Orientation.Horizontal)
        dock.raise_()

    def reset_dock_layout(self) -> None:
        """Reset both dock widgets back to the default left side-by-side layout."""
        self._thumbs_dock.setFloating(False)
        self._props_dock.setFloating(False)
        self._workspace.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._thumbs_dock)
        self._workspace.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._props_dock)
        self._workspace.splitDockWidget(
            self._thumbs_dock, self._props_dock, Qt.Orientation.Horizontal
        )
        self._thumbnails.set_horizontal_mode(False)
        self.set_thumbnails_visible(True)
        self.set_properties_visible(True)
        self._workspace.resizeDocks(
            [self._thumbs_dock, self._props_dock], [200, 332], Qt.Orientation.Horizontal
        )

    def set_thumbnails_visible(self, visible: bool) -> None:
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._left_tabs.setVisible(visible)
            self._thumbs_dock.setVisible(visible)
            if visible:
                self._ensure_dock_reachable(
                    self._thumbs_dock, Qt.DockWidgetArea.LeftDockWidgetArea, 200
                )
            self._toggle_thumbs_btn.blockSignals(True)
            self._toggle_thumbs_btn.setChecked(visible)
            self._toggle_thumbs_btn.blockSignals(False)
            self._v_thumbs_btn.blockSignals(True)
            self._v_thumbs_btn.setChecked(visible)
            self._v_thumbs_btn.blockSignals(False)
        finally:
            self._syncing_docks = False

    def set_properties_visible(self, visible: bool) -> None:
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._properties_panel.setVisible(visible)
            self._props_dock.setVisible(visible)
            if visible:
                self._ensure_dock_reachable(
                    self._props_dock, Qt.DockWidgetArea.LeftDockWidgetArea, 348
                )
            self._toggle_props_btn.blockSignals(True)
            self._toggle_props_btn.setChecked(visible)
            self._toggle_props_btn.blockSignals(False)
            self._v_props_btn.blockSignals(True)
            self._v_props_btn.setChecked(visible)
            self._v_props_btn.blockSignals(False)
        finally:
            self._syncing_docks = False

    def set_mode(self, mode: ViewerMode) -> None:
        self._canvas.set_mode(mode)
        btn = self._mode_buttons.get(mode)
        if btn is not None:
            if not btn.isChecked():
                btn.setChecked(True)
        else:
            checked = self._mode_group.checkedButton()
            if checked is not None:
                self._mode_group.setExclusive(False)
                checked.setChecked(False)
                self._mode_group.setExclusive(True)
        for m, btn_list in self._synced_mode_buttons.items():
            for sb in btn_list:
                sb.blockSignals(True)
                sb.setChecked(m is mode)
                sb.blockSignals(False)
        for qm, qbtn in self._quick_mode_buttons.items():
            qbtn.blockSignals(True)
            qbtn.setChecked(qm is mode)
            qbtn.blockSignals(False)
        is_nat_text = mode is ViewerMode.DETECT_TEXT_AREA
        is_nat_obj = mode is ViewerMode.DETECT_OBJECTS_AREA
        self._native_text_mode = is_nat_text
        self._native_objects_mode = is_nat_obj
        self._native_text_btn.blockSignals(True)
        self._native_objects_btn.blockSignals(True)
        self._native_text_btn.setChecked(is_nat_text)
        self._native_objects_btn.setChecked(is_nat_obj)
        self._native_text_btn.blockSignals(False)
        self._native_objects_btn.blockSignals(False)
        self._refresh_native_area_hint()
        if self._canvas._is_paint_mode(mode):
            self._sync_brush_controls()
        if self._editing_target is None:
            self._update_edit_mode_ui()

    def set_calibration(self, calibration: ScaleCalibration) -> None:
        self._session.set_default_calibration(calibration, update_existing=False)
        self._canvas.set_calibration(calibration)
        self._sync_scale_controls(calibration)
        self._refresh_active_annot_length()
        self._refresh_doc_info()

    def set_default_file_scale(
        self,
        calibration: ScaleCalibration,
        *,
        update_existing: bool = True,
    ) -> None:
        before = self._session.capture_snapshot()
        prev_target = self._editing_target
        self._session.set_default_calibration(calibration, update_existing=update_existing)
        self._canvas.set_calibration(calibration)
        self._sync_scale_controls(calibration)
        self._reload_current_page_overlays()
        if prev_target is not None:
            kind, uid = prev_target
            self._editing_target = prev_target
            self._canvas.select_overlay(kind, uid)
            if kind == "measurement":
                meas = self._session.get_measurement(uid)
                if meas is not None:
                    self._load_measurement_into_controls(meas.spec, meas.uses_default_scale)
            elif kind == "annotation":
                self._refresh_active_annot_length()
            self._update_edit_mode_ui()
        self._push_snapshot(before, "Set default scale")
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def set_unit(self, unit: MeasureUnit) -> None:
        self._session.set_unit(unit)
        self._canvas.set_unit(unit)
        self._unit_combo.blockSignals(True)
        idx = self._unit_combo.findData(unit)
        if idx >= 0:
            self._unit_combo.setCurrentIndex(idx)
        self._unit_combo.blockSignals(False)
        self._meas_ribbon_unit_combo.blockSignals(True)
        r_idx = self._meas_ribbon_unit_combo.findData(unit)
        if r_idx >= 0:
            self._meas_ribbon_unit_combo.setCurrentIndex(r_idx)
        self._meas_ribbon_unit_combo.blockSignals(False)
        self._refresh_active_annot_length()

    def go_to_page(self, index_0based: int) -> None:
        if self._session.page_count == 0:
            return
        if index_0based < 0 or index_0based >= self._session.page_count:
            return
        if index_0based == self._current_page_index and self._canvas.page_item is not None:
            return
        self._current_page_index = index_0based
        self._load_current_page()
        self._thumbnails.select_page(index_0based)
        self._update_doc_controls()
        self._refresh_doc_info()

    def add_measurement(
        self,
        spec: MeasurementSpec,
        *,
        uses_default_scale: bool = True,
    ) -> int:
        if self._session.page_count == 0:
            raise InvalidInputError("No PDF document is currently open.")
        before = self._session.capture_snapshot()
        page_idx = max(0, min(self._session.page_count - 1, spec.page_number - 1))
        page_uid = self._session.page_uid_at(page_idx)
        entry = self._session.add_measurement(
            page_uid, spec, uses_default_scale=uses_default_scale
        )
        if page_idx == self._current_page_index:
            self._canvas.add_measurement_overlay(
                entry.uid,
                entry.spec,
                z_order=entry.z_order,
                locked=entry.locked,
                group_id=entry.group_id,
            )
        self._push_snapshot(before, "Add measurement")
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return entry.uid

    def add_stamp(self, spec: StampSpec) -> int:
        if self._session.page_count == 0:
            raise InvalidInputError("No PDF document is currently open.")
        before = self._session.capture_snapshot()
        page_idx = max(0, min(self._session.page_count - 1, spec.placement.page_number - 1))
        page_uid = self._session.page_uid_at(page_idx)
        entry = self._session.add_stamp(page_uid, spec)
        if page_idx == self._current_page_index:
            self._canvas.add_stamp_overlay(
                entry.uid,
                entry.spec,
                z_order=entry.z_order,
                locked=entry.locked,
                group_id=entry.group_id,
            )
        self._push_snapshot(before, "Add stamp")
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return entry.uid

    def add_annotation(self, spec: AnnotationSpec) -> int:
        if self._session.page_count == 0:
            raise InvalidInputError("No PDF document is currently open.")
        before = self._session.capture_snapshot()
        page_idx = max(0, min(self._session.page_count - 1, spec.page_number - 1))
        page_uid = self._session.page_uid_at(page_idx)
        entry = self._session.add_annotation(page_uid, spec)
        if page_idx == self._current_page_index:
            self._canvas.add_annotation_overlay(
                entry.uid,
                entry.spec,
                z_order=entry.z_order,
                locked=entry.locked,
                group_id=entry.group_id,
            )
        self._push_snapshot(before, "Add annotation")
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return entry.uid

    def add_redaction(self, spec: RedactionBox) -> int:
        if self._session.page_count == 0:
            raise InvalidInputError("No PDF document is currently open.")
        before = self._session.capture_snapshot()
        page_idx = max(0, min(self._session.page_count - 1, spec.page_number - 1))
        page_uid = self._session.page_uid_at(page_idx)
        entry = self._session.add_redaction(page_uid, spec)
        if page_idx == self._current_page_index:
            self._canvas.add_redaction_overlay(
                entry.uid,
                entry.spec,
                z_order=entry.z_order,
                locked=entry.locked,
                group_id=entry.group_id,
            )
        self._push_snapshot(before, "Add redaction")
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return entry.uid

    @property
    def grid_mode(self) -> GridSnapMode:
        return self._canvas.grid_mode

    def set_grid_mode(self, mode: GridSnapMode) -> None:
        self._canvas.set_grid_mode(mode)
        self._grid_mode_btn.blockSignals(True)
        self._grid_mode_btn.setChecked(mode is GridSnapMode.GLOBAL)
        self._grid_mode_btn.blockSignals(False)
        self._update_grid_mode_button()

    def _update_grid_mode_button(self) -> None:
        if not hasattr(self, "_grid_mode_btn"):
            return
        is_global = self._canvas.grid_mode is GridSnapMode.GLOBAL
        key = "viewer_grid_global" if is_global else "viewer_grid_object"
        self._grid_mode_btn.setText(self._t(key))
        self._grid_mode_btn.setToolTip(self._t("viewer_grid_tooltip"))

    def _on_grid_mode_toggled(self, checked: bool) -> None:
        mode = GridSnapMode.GLOBAL if checked else GridSnapMode.OBJECT
        self._canvas.set_grid_mode(mode)
        if self._prefs is not None:
            self._prefs.set_grid_mode(mode.value)
        self._update_grid_mode_button()

    def _on_mode_shortcut(self, mode: object) -> None:
        if isinstance(mode, ViewerMode):
            self.set_mode(mode)

    def _sync_properties_target(self, kind: str, uid: int, *, open_dock: bool) -> bool:
        if kind == "stamp":
            entry = self._session.get_stamp(uid)
            if entry is None:
                return False
            self._editing_target = ("stamp", uid)
            self._load_stamp_into_controls(entry.spec)
        elif kind == "measurement":
            meas = self._session.get_measurement(uid)
            if meas is None:
                return False
            self._editing_target = ("measurement", uid)
            self._load_measurement_into_controls(meas.spec, meas.uses_default_scale)
        elif kind == "annotation":
            ann = self._session.get_annotation(uid)
            if ann is None:
                return False
            self._editing_target = ("annotation", uid)
            self._load_annotation_into_controls(ann.spec)
        elif kind == "redaction":
            red = self._session.get_redaction(uid)
            if red is None:
                return False
            self._editing_target = ("redaction", uid)
            self._load_redaction_into_controls(red.spec)
        else:
            return False

        self._update_edit_mode_ui()
        if open_dock:
            self.set_properties_visible(True)
        return True

    def edit_element(self, kind: str, uid: int) -> None:
        if not self._sync_properties_target(kind, uid, open_dock=True):
            return
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlay(kind, uid)

    def _on_system_clipboard_changed(self) -> None:
        self._internal_clipboard.clear()
        self._paste_cascade = 0
        self._update_action_states()

    def copy_selected(self) -> int:
        """Copy currently selected overlays into the internal clipboard."""
        keys = self._active_selected_keys()
        copied: list[tuple[str, object]] = []
        for kind, uid in keys:
            if kind == "measurement" and (m := self._session.get_measurement(uid)) is not None:
                copied.append((kind, (m.spec, m.uses_default_scale)))
            elif kind == "stamp" and (s := self._session.get_stamp(uid)) is not None:
                copied.append((kind, s.spec))
            elif kind == "annotation" and (a := self._session.get_annotation(uid)) is not None:
                copied.append((kind, a.spec))
            elif kind == "redaction" and (r := self._session.get_redaction(uid)) is not None:
                copied.append((kind, r.spec))
        if copied:
            self._internal_clipboard = copied
            self._paste_cascade = 0
            self._update_action_states()
        return len(copied)

    def _clone_specs_onto_current_page(
        self,
        entries: list[tuple[str, object]],
        offset_x: float,
        offset_y: float,
        desc: str,
    ) -> list[tuple[str, int]]:
        if self._session.page_count == 0 or not entries:
            return []
        before = self._session.capture_snapshot()
        page_uid = self._session.page_uid_at(self._current_page_index)
        page_num = self._current_page_index + 1
        created_keys: list[tuple[str, int]] = []
        for kind, payload in entries:
            if kind == "measurement":
                assert isinstance(payload, tuple)
                m_spec, uses_default = payload
                assert isinstance(m_spec, MeasurementSpec)
                new_pts = tuple(Point2D(p.x + offset_x, p.y + offset_y) for p in m_spec.points)
                cloned_m = replace(m_spec, page_number=page_num, points=new_pts)
                entry_m = self._session.add_measurement(
                    page_uid, cloned_m, uses_default_scale=bool(uses_default)
                )
                created_keys.append(("measurement", entry_m.uid))
            elif kind == "stamp" and isinstance(payload, StampSpec):
                pl = payload.placement
                cloned_s = replace(
                    payload,
                    placement=replace(
                        pl, page_number=page_num, x=pl.x + offset_x, y=pl.y + offset_y
                    ),
                )
                entry_s = self._session.add_stamp(page_uid, cloned_s)
                created_keys.append(("stamp", entry_s.uid))
            elif kind == "annotation" and isinstance(payload, AnnotationSpec):
                if payload.kind in (AnnotationKind.ARROW, AnnotationKind.HIGHLIGHT) and (
                    len(payload.points) >= 2
                ):
                    new_apts = tuple(
                        Point2D(p.x + offset_x, p.y + offset_y) for p in payload.points
                    )
                    cloned_a = replace(payload, page_number=page_num, points=new_apts)
                else:
                    new_anchor = (
                        Point2D(payload.anchor.x + offset_x, payload.anchor.y + offset_y)
                        if payload.anchor is not None
                        else None
                    )
                    cloned_a = replace(
                        payload,
                        page_number=page_num,
                        x=payload.x + offset_x,
                        y=payload.y + offset_y,
                        anchor=new_anchor,
                    )
                entry_a = self._session.add_annotation(page_uid, cloned_a)
                created_keys.append(("annotation", entry_a.uid))
            elif kind == "redaction" and isinstance(payload, RedactionBox):
                cloned_r = replace(
                    payload,
                    page_number=page_num,
                    x=payload.x + offset_x,
                    y=payload.y + offset_y,
                )
                entry_r = self._session.add_redaction(page_uid, cloned_r)
                created_keys.append(("redaction", entry_r.uid))
        if created_keys:
            self._push_snapshot(before, desc)
            self._reload_current_page_overlays()
            self._canvas.select_overlays(created_keys)
            self._refresh_overlays_list()
            self._update_save_button_label()
            self._refresh_doc_info()
        return created_keys

    def duplicate_selected(self) -> list[tuple[str, int]]:
        """Duplicate currently selected overlays in-place with a small offset."""
        keys = self._active_selected_keys()
        if not keys:
            return []
        entries: list[tuple[str, object]] = []
        for kind, uid in keys:
            if kind == "measurement" and (m := self._session.get_measurement(uid)) is not None:
                entries.append((kind, (m.spec, m.uses_default_scale)))
            elif kind == "stamp" and (s := self._session.get_stamp(uid)) is not None:
                entries.append((kind, s.spec))
            elif kind == "annotation" and (a := self._session.get_annotation(uid)) is not None:
                entries.append((kind, a.spec))
            elif kind == "redaction" and (r := self._session.get_redaction(uid)) is not None:
                entries.append((kind, r.spec))
        return self._clone_specs_onto_current_page(entries, 18.0, 18.0, "Duplicate overlays")

    def paste_from_clipboard(self) -> tuple[str, int] | None:
        """Paste internal copied overlays, or an image/text from the system clipboard."""
        if self._session.page_count == 0:
            return None
        if self._internal_clipboard:
            self._paste_cascade += 1
            offset = 18.0 * self._paste_cascade
            created = self._clone_specs_onto_current_page(
                self._internal_clipboard, offset, offset, "Paste overlays"
            )
            return created[0] if created else None
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if mime is None:
            return None

        page = self._session.get_pymupdf_page(self._current_page_index)
        cx = float(page.rect.width) * 0.5
        cy = float(page.rect.height) * 0.5

        if mime.hasImage():
            qimg = clipboard.image()
            if not qimg.isNull():
                buf = QBuffer()
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                qimg.save(buf, "PNG")
                img_path = self._session.store_clipboard_image(bytes(buf.data()))
                w = min(float(qimg.width()), float(page.rect.width) * 0.4)
                aspect = qimg.width() / max(1, qimg.height())
                h = max(16.0, w / aspect)
                spec = StampSpec(
                    kind=StampKind.IMAGE,
                    image_path=img_path,
                    placement=StampPlacement(
                        page_number=self._current_page_index + 1,
                        x=cx - w * 0.5,
                        y=cy - h * 0.5,
                        width=max(24.0, w),
                        height=h,
                        opacity=1.0,
                    ),
                )
                uid = self.add_stamp(spec)
                self.set_mode(ViewerMode.SELECT)
                self._canvas.select_overlay("stamp", uid)
                return ("stamp", uid)

        text = mime.text().strip() if mime.hasText() else ""
        if text:
            spec_a = AnnotationSpec(
                page_number=self._current_page_index + 1,
                kind=AnnotationKind.TEXT,
                x=max(10.0, cx - 90.0),
                y=max(10.0, cy - 22.0),
                width=180.0,
                height=44.0,
                text=text,
            )
            uid = self.add_annotation(spec_a)
            self.set_mode(ViewerMode.SELECT)
            self._canvas.select_overlay("annotation", uid)
            return ("annotation", uid)
        return None

    def _active_selected_keys(self) -> list[tuple[str, int]]:
        keys = self._canvas.selected_overlay_keys()
        if keys:
            return keys
        item = self._overlays_list.currentItem()
        if item is not None:
            data = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(data, tuple) and len(data) == 2:
                return [(data[0], data[1])]
        return []

    def group_selected(self) -> None:
        keys = self._active_selected_keys()
        if len(keys) < 2:
            return
        before = self._session.capture_snapshot()
        gid = self._session.group_items(keys)
        if gid is None:
            return
        self._push_snapshot(before, "Group items")
        self._reload_current_page_overlays()
        self._canvas.select_overlays(keys)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def ungroup_selected(self) -> None:
        keys = self._active_selected_keys()
        if not keys:
            return
        before = self._session.capture_snapshot()
        self._session.ungroup_items(keys)
        self._push_snapshot(before, "Ungroup items")
        self._reload_current_page_overlays()
        self._canvas.select_overlays(keys)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def toggle_lock_selected(self) -> None:
        keys = self._active_selected_keys()
        if not keys:
            return
        before = self._session.capture_snapshot()
        any_unlocked = any(not self._session.is_locked(k, u) for k, u in keys)
        self._session.set_locked(keys, any_unlocked)
        self._push_snapshot(before, "Toggle lock")
        self._reload_current_page_overlays()
        self._canvas.select_overlays(keys)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def change_selected_z_order(self, action: str) -> None:
        keys = self._active_selected_keys()
        if not keys:
            return
        kind, uid = keys[0]
        before = self._session.capture_snapshot()
        if not self._session.change_z_order(kind, uid, action):
            return
        self._push_snapshot(before, f"Z-order {action}")
        self._reload_current_page_overlays()
        self._canvas.select_overlay(kind, uid)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def rotate_current_page(self, degrees: int = 90) -> None:
        if self._session.page_count == 0:
            return
        before = self._session.capture_snapshot()
        self._session.rotate_page(self._current_page_index, degrees)
        self._push_snapshot(before, "Rotate page")
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_save_button_label()
        self._refresh_doc_info()

    def delete_current_page(self) -> None:
        if self._session.page_count <= 1:
            return
        before = self._session.capture_snapshot()
        try:
            new_idx = self._session.delete_page(self._current_page_index)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self._current_page_index = new_idx
        self._editing_target = None
        self._push_snapshot(before, "Delete page")
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def move_current_page(self, delta: int) -> None:
        if self._session.page_count == 0:
            return
        before = self._session.capture_snapshot()
        new_idx = self._session.move_page(self._current_page_index, delta)
        if new_idx == self._current_page_index:
            return
        self._current_page_index = new_idx
        self._push_snapshot(before, "Move page")
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_doc_controls()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def clear_overlays(self) -> None:
        before = self._session.capture_snapshot()
        self._session.clear_overlays()
        self._canvas.clear_overlays()
        self._editing_target = None
        self._push_snapshot(before, "Clear overlays")
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def save_annotated_copy(
        self,
        output_path: Path,
        *,
        flatten: bool = False,
        allow_overwrite: bool = False,
    ) -> OperationResult:
        return self._session.save_copy(
            Path(output_path),
            flatten=flatten,
            allow_overwrite=allow_overwrite,
        )

    # ------------------------------------------------------------------
    # Drag & drop on tab
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if extract_dropped_pdf(event.mimeData().urls()) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if extract_dropped_pdf(event.mimeData().urls()) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        pdf_path = extract_dropped_pdf(event.mimeData().urls())
        if pdf_path is not None:
            event.acceptProposedAction()
            self._on_pdf_dropped(pdf_path)
            return
        super().dropEvent(event)

    def _on_pdf_dropped(self, path: Path) -> None:
        try:
            self.open_document(path)
        except Exception as exc:
            self._emit_error(str(exc))

    # ------------------------------------------------------------------
    # Internal helpers & slots
    # ------------------------------------------------------------------

    def _doc_key(self) -> str:
        return f"{self._session.path}::r{self._session.revision}"

    def _refresh_thumbnails(self) -> None:
        if self._session.page_count == 0:
            self._thumbnails.clear()
            return
        self._thumbnails.populate_session(
            self._session,
            self._tile_cache,
            selected_index=self._current_page_index,
        )

    def _refresh_bookmarks_list(self) -> None:
        self._bookmarks_list.clear()
        for idx, bm in enumerate(self._session.bookmarks):
            indent = "  " * max(0, bm.level - 1)
            item = QListWidgetItem(f"{indent}{bm.title} (p. {bm.page_number})")
            item.setData(Qt.ItemDataRole.UserRole, (idx, bm.page_number))
            self._bookmarks_list.addItem(item)

    def _on_bookmark_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            self.go_to_page(int(data[1]) - 1)

    def _on_add_bookmark_clicked(self) -> None:
        if self._session.page_count == 0:
            return
        title, ok = QInputDialog.getText(
            self,
            self._t("viewer_bookmark_prompt_title"),
            self._t("viewer_bookmark_prompt_label"),
        )
        if not ok or not title.strip():
            return
        before = self._session.capture_snapshot()
        bms = list(self._session.bookmarks)
        bms.append(
            BookmarkEntry(
                level=1, title=title.strip(), page_number=self._current_page_index + 1
            )
        )
        self._session.set_bookmarks(bms)
        self._push_snapshot(before, "Add bookmark")
        self._refresh_bookmarks_list()
        self._update_save_button_label()

    def _on_delete_bookmark_clicked(self) -> None:
        row = self._bookmarks_list.currentRow()
        if row < 0 or row >= len(self._session.bookmarks):
            return
        before = self._session.capture_snapshot()
        bms = list(self._session.bookmarks)
        bms.pop(row)
        self._session.set_bookmarks(bms)
        self._push_snapshot(before, "Delete bookmark")
        self._refresh_bookmarks_list()
        self._update_save_button_label()

    def _load_current_page(self) -> None:
        if self._session.page_count == 0:
            return
        page = self._session.get_pymupdf_page(self._current_page_index)
        page_uid = self._session.page_uid_at(self._current_page_index)
        entry = self._session.pages[self._current_page_index]
        self._canvas.set_page(
            page,
            self._doc_key(),
            self._current_page_index,
            self._tile_cache,
            doc_path=self._session.path,
            source_page_index=entry.source_index,
            page_rotation=entry.effective_rotation,
            page_rotation_delta=entry.rotation_delta,
        )
        self._canvas.load_paint_strokes(
            self._session.get_paint_strokes(page_uid),
            legacy_png=self._session.get_paint_layer(page_uid),
        )
        self._reload_current_page_overlays()

    def _reload_current_page_overlays(self) -> None:
        self._canvas.clear_overlays()
        if self._session.page_count == 0:
            return
        page_uid = self._session.page_uid_at(self._current_page_index)
        for meas in self._session.measurements_for_page(page_uid):
            self._canvas.add_measurement_overlay(
                meas.uid,
                meas.spec,
                z_order=meas.z_order,
                locked=meas.locked,
                group_id=meas.group_id,
            )
        for stamp in self._session.stamps_for_page(page_uid):
            self._canvas.add_stamp_overlay(
                stamp.uid,
                stamp.spec,
                z_order=stamp.z_order,
                locked=stamp.locked,
                group_id=stamp.group_id,
            )
        for ann in self._session.annotations_for_page(page_uid):
            self._canvas.add_annotation_overlay(
                ann.uid,
                ann.spec,
                z_order=ann.z_order,
                locked=ann.locked,
                group_id=ann.group_id,
            )
        for red in self._session.redactions_for_page(page_uid):
            self._canvas.add_redaction_overlay(
                red.uid,
                red.spec,
                z_order=red.z_order,
                locked=red.locked,
                group_id=red.group_id,
            )
        self._canvas.set_flattened_overlays(self._session.flattened_overlays_for_page(page_uid))
        cur_page_num = self._current_page_index + 1
        if (
            self._detected_native_objs
            and self._detected_native_objs[0].page_number == cur_page_num
        ):
            self._canvas.set_native_objects(
                self._detected_native_objs,
                self._session.native_edits_for_page(page_uid),
                region_rect=self._last_native_clip_rect,
            )
        else:
            self._detected_native_objs = []
            self._selected_native_obj = None
            self._last_native_clip_rect = None
            self._native_edit_group.setVisible(False)
            self._canvas.clear_native_objects()

    def _sync_scale_controls(self, calibration: ScaleCalibration) -> None:
        self._active_scale_value.setText(calibration.label)
        for combo in (self._scale_combo, self._meas_ribbon_scale_combo):
            combo.blockSignals(True)
            matched = False
            if calibration.scale_ratio is not None:
                for i in range(combo.count()):
                    data = combo.itemData(i)
                    if (
                        isinstance(data, (int, float))
                        and abs(data - calibration.scale_ratio) < 1e-6
                    ):
                        combo.setCurrentIndex(i)
                        matched = True
                        break
            if not matched:
                combo.setCurrentIndex(combo.count() - 1)
            combo.blockSignals(False)

    def _update_save_button_label(self) -> None:
        base = self._t("viewer_save_copy")
        suffix = " *" if self._session.is_dirty else ""
        self._save_btn.setText(f"{base}{suffix}")
        self._set_enabled_with_reason(
            self._save_btn,
            self._session.page_count > 0,
            f"{base}{suffix} (Ctrl+S)",
            "reason_no_document",
        )
        self._sync_doc_tab_bar_labels()
        self.session_state_changed.emit()

    def _has_pasteable_clipboard(self) -> bool:
        if self._internal_clipboard:
            return True
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        mime = clipboard.mimeData()
        if mime is None:
            return False
        if mime.hasImage():
            return True
        return bool(mime.hasText() and mime.text().strip())

    def _update_action_states(self) -> None:
        """Synchronize enabled/disabled states and reason tooltips across ribbon & panels."""
        count = self._session.page_count
        has_doc = count > 0
        keys = self._active_selected_keys() if has_doc else []
        has_sel = bool(keys)
        can_del = has_doc and any(not self._session.is_locked(k, u) for k, u in keys)
        can_flatten = has_doc and any(
            k in ("measurement", "stamp", "annotation") for k, _u in keys
        )
        has_paste = has_doc and self._has_pasteable_clipboard()
        has_group = has_doc and any(
            (meta := self._session.get_overlay_meta(k, u)) is not None and meta[2] is not None
            for k, u in keys
        )
        sel_reason = "reason_no_document" if not has_doc else "reason_no_selection"
        del_reason = (
            "reason_no_document"
            if not has_doc
            else ("reason_locked" if keys and not can_del else "reason_no_selection")
        )
        paste_reason = "reason_no_document" if not has_doc else "reason_empty_clipboard"
        flat_reason = (
            "reason_no_document"
            if not has_doc
            else ("reason_no_selection" if not keys else "reason_cannot_flatten")
        )

        # Synced ribbon action buttons across all 4 ribbon tabs
        for btn, _icon_name, tkey in self._synced_action_buttons:
            label = self._t(tkey)
            if tkey == "viewer_copy":
                self._set_enabled_with_reason(btn, has_sel, f"{label} (Ctrl+C)", sel_reason)
            elif tkey == "viewer_paste":
                self._set_enabled_with_reason(btn, has_paste, f"{label} (Ctrl+V)", paste_reason)
            elif tkey == "viewer_duplicate":
                self._set_enabled_with_reason(btn, has_sel, f"{label} (Ctrl+D)", sel_reason)
            elif tkey == "viewer_delete_short":
                self._set_enabled_with_reason(btn, can_del, f"{label} (Del)", del_reason)
            else:
                self._set_enabled_with_reason(btn, has_doc, label, "reason_no_document")

        # Legacy utility buttons
        self._set_enabled_with_reason(
            self._copy_btn, has_sel, f"{self._t('viewer_copy')} (Ctrl+C)", sel_reason
        )
        self._set_enabled_with_reason(
            self._paste_btn, has_paste, f"{self._t('viewer_paste')} (Ctrl+V)", paste_reason
        )
        self._set_enabled_with_reason(
            self._dup_btn, has_sel, f"{self._t('viewer_duplicate')} (Ctrl+D)", sel_reason
        )
        self._set_enabled_with_reason(
            self._send_to_btn, has_doc, self._t("viewer_send_to"), "reason_no_document"
        )

        # View ribbon & zoom combos/slider
        for btn, tkey in (
            (self._v_zoom_in_btn, "view_zoom_in"),
            (self._v_zoom_out_btn, "view_zoom_out"),
            (self._v_zoom_100_btn, "view_zoom_100"),
            (self._v_fit_w_btn, "viewer_fit_width"),
            (self._v_fit_p_btn, "viewer_fit_page"),
            (self._v_rot_l_btn, "view_rotate_left"),
            (self._v_rot_r_btn, "view_rotate_right"),
            (self._status_zoom_out_btn, "view_zoom_out"),
            (self._status_zoom_in_btn, "view_zoom_in"),
        ):
            self._set_enabled_with_reason(btn, has_doc, self._t(tkey), "reason_no_document")
        for z_combo in self._synced_zoom_combos:
            z_combo.setEnabled(has_doc)
        self._zoom_slider.setEnabled(has_doc)

        # Page navigation buttons
        can_prev = has_doc and self._current_page_index > 0
        can_next = has_doc and self._current_page_index < count - 1
        prev_reason = "reason_no_document" if not has_doc else "reason_first_page"
        next_reason = "reason_no_document" if not has_doc else "reason_last_page"
        self._set_enabled_with_reason(self._first_page_btn, can_prev, "<<", prev_reason)
        self._set_enabled_with_reason(self._prev_btn, can_prev, "<", prev_reason)
        self._set_enabled_with_reason(self._next_btn, can_next, ">", next_reason)
        self._set_enabled_with_reason(self._last_page_btn, can_next, ">>", next_reason)

        # Flatten item buttons
        for fbtn in (
            self._flatten_item_comment_btn,
            self._flatten_item_measure_btn,
            self._flatten_selected_props_btn,
        ):
            self._set_enabled_with_reason(
                fbtn, can_flatten, self._t("viewer_flatten_item_tip"), flat_reason
            )

        # Properties overlay organizer buttons
        self._set_enabled_with_reason(
            self._group_btn,
            len(keys) >= 2,
            self._t("viewer_group_btn"),
            "reason_no_document" if not has_doc else "reason_need_two_items",
        )
        self._set_enabled_with_reason(
            self._ungroup_btn,
            has_group,
            self._t("viewer_ungroup_btn"),
            "reason_no_document" if not has_doc else "reason_not_grouped",
        )
        self._set_enabled_with_reason(
            self._lock_btn, has_sel, self._t("viewer_lock_btn"), sel_reason
        )
        for zbtn, zkey in (
            (self._z_front_btn, "viewer_z_front"),
            (self._z_up_btn, "viewer_z_forward"),
            (self._z_down_btn, "viewer_z_backward"),
            (self._z_back_btn, "viewer_z_back"),
        ):
            self._set_enabled_with_reason(zbtn, has_sel, self._t(zkey), sel_reason)
        self._set_enabled_with_reason(
            self._delete_overlay_btn, can_del, self._t("viewer_delete_overlay"), del_reason
        )
        has_any_ov = has_doc and bool(
            self._session.all_measurements()
            or self._session.all_stamps()
            or self._session.all_annotations()
            or self._session.all_redactions()
        )
        self._set_enabled_with_reason(
            self._clear_overlays_btn, has_any_ov, self._t("viewer_clear_overlays"), sel_reason
        )
        self._on_undo_stack_state_changed(self._undo_stack)
        self.session_state_changed.emit()

    def _update_doc_controls(self) -> None:
        count = self._session.page_count
        has_doc = count > 0
        self._save_btn.setEnabled(has_doc)
        self._zoom_in_btn.setEnabled(has_doc)
        self._zoom_out_btn.setEnabled(has_doc)
        self._fit_width_btn.setEnabled(has_doc)
        self._fit_page_btn.setEnabled(has_doc)
        self._v_thumbs_btn.blockSignals(True)
        self._v_thumbs_btn.setChecked(self._toggle_thumbs_btn.isChecked())
        self._v_thumbs_btn.blockSignals(False)
        self._v_props_btn.blockSignals(True)
        self._v_props_btn.setChecked(self._toggle_props_btn.isChecked())
        self._v_props_btn.blockSignals(False)

        self._page_spin.blockSignals(True)
        self._page_spin.setEnabled(has_doc)
        self._page_spin.setMaximum(max(1, count))
        self._page_spin.setValue(self._current_page_index + 1 if has_doc else 1)
        self._page_spin.blockSignals(False)
        self._page_total_label.setText(f"/ {count}")
        self._update_action_states()

    def _refresh_doc_info(self) -> None:
        if self._session.page_count == 0 or self._session.path is None:
            self._doc_info_label.setText(self._t("viewer_no_document"))
            return
        page = self._session.get_pymupdf_page(self._current_page_index)
        w_mm = page.rect.width * 25.4 / 72.0
        h_mm = page.rect.height * 25.4 / 72.0
        dirty_mark = "*" if self._session.is_dirty else ""
        scale_lbl = self._session.default_calibration.label
        self._doc_info_label.setText(
            f"{self._session.path.name}{dirty_mark} — {w_mm:.0f} × {h_mm:.0f} mm — {scale_lbl}"
        )

    def _meta_tags(self, locked: bool, group_id: int | None) -> str:
        tags = ""
        if locked:
            tags += " [L]"
        if group_id is not None:
            tags += f" [G{group_id}]"
        return tags

    def _refresh_overlays_list(self) -> None:
        self._overlays_list.clear()
        for meas in self._session.all_measurements():
            disp_idx = self._session.display_index_for_uid(meas.page_uid)
            page_num = (disp_idx + 1) if disp_idx is not None else meas.spec.page_number
            val = evaluate_measurement(meas.spec)
            shown = meas.spec.label_override if meas.spec.label_override else val.formatted
            tags = self._meta_tags(meas.locked, meas.group_id)
            ind = " [I]" if not meas.uses_default_scale else ""
            item = QListWidgetItem(f"P{page_num} | {meas.spec.kind.value}: {shown}{ind}{tags}")
            item.setData(Qt.ItemDataRole.UserRole, ("measurement", meas.uid))
            self._overlays_list.addItem(item)
        for stamp in self._session.all_stamps():
            disp_idx = self._session.display_index_for_uid(stamp.page_uid)
            page_num = (disp_idx + 1) if disp_idx is not None else stamp.spec.placement.page_number
            tags = self._meta_tags(stamp.locked, stamp.group_id)
            item = QListWidgetItem(
                f"P{page_num} | {_stamp_display_label(stamp.spec, self._lang)}{tags}"
            )
            item.setData(Qt.ItemDataRole.UserRole, ("stamp", stamp.uid))
            self._overlays_list.addItem(item)
        for ann in self._session.all_annotations():
            disp_idx = self._session.display_index_for_uid(ann.page_uid)
            page_num = (disp_idx + 1) if disp_idx is not None else ann.spec.page_number
            tags = self._meta_tags(ann.locked, ann.group_id)
            label = ann.spec.text[:24] if ann.spec.text else ann.spec.kind.value
            item = QListWidgetItem(f"P{page_num} | {ann.spec.kind.value}: {label}{tags}")
            item.setData(Qt.ItemDataRole.UserRole, ("annotation", ann.uid))
            self._overlays_list.addItem(item)
        for red in self._session.all_redactions():
            disp_idx = self._session.display_index_for_uid(red.page_uid)
            page_num = (disp_idx + 1) if disp_idx is not None else red.spec.page_number
            tags = self._meta_tags(red.locked, red.group_id)
            label = red.spec.overlay_text or "REDACT"
            item = QListWidgetItem(f"P{page_num} | redact: {label}{tags}")
            item.setData(Qt.ItemDataRole.UserRole, ("redaction", red.uid))
            self._overlays_list.addItem(item)
        if hasattr(self, "_objects_list"):
            self._refresh_objects_dock()

    def _build_objects_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(4)
        self._objects_filter_combo = QComboBox()
        self._objects_filter_combo.currentIndexChanged.connect(self._refresh_objects_dock)
        self._objects_search = QLineEdit()
        self._objects_search.textChanged.connect(self._refresh_objects_dock)
        top.addWidget(self._objects_filter_combo)
        top.addWidget(self._objects_search, stretch=1)
        layout.addLayout(top)
        self._objects_list = QListWidget()
        self._objects_list.itemClicked.connect(self._on_objects_list_clicked)
        self._objects_list.itemDoubleClicked.connect(self._on_overlay_list_double_clicked)
        layout.addWidget(self._objects_list, stretch=1)
        return panel

    def set_objects_visible(self, visible: bool) -> None:
        """Show or hide the Active-Document Objects List dock."""
        self._objects_panel.setVisible(visible)
        self._objects_dock.setVisible(visible)
        if visible:
            self._refresh_objects_dock()

    def _refresh_objects_dock(self) -> None:
        if not hasattr(self, "_objects_list"):
            return
        self._objects_list.clear()
        kind_filter = self._objects_filter_combo.currentData() or "all"
        needle = self._objects_search.text().strip().lower()

        def _push(kind: str, page_num: int, label: str, uid: int, tags: str = "") -> None:
            if kind_filter != "all" and kind_filter != kind:
                return
            text = f"P{page_num} | {kind}: {label}{tags}"
            if needle and needle not in text.lower():
                return
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, (kind, uid))
            self._objects_list.addItem(it)

        for meas in self._session.all_measurements():
            di = self._session.display_index_for_uid(meas.page_uid)
            pn = (di + 1) if di is not None else meas.spec.page_number
            val = evaluate_measurement(meas.spec)
            _push(
                "measurement",
                pn,
                val.formatted,
                meas.uid,
                self._meta_tags(meas.locked, meas.group_id),
            )
        for ann in self._session.all_annotations():
            di = self._session.display_index_for_uid(ann.page_uid)
            pn = (di + 1) if di is not None else ann.spec.page_number
            lbl = ann.spec.text[:28] if ann.spec.text else ann.spec.kind.value
            _push(
                "annotation",
                pn,
                lbl,
                ann.uid,
                self._meta_tags(ann.locked, ann.group_id),
            )
        for st in self._session.all_stamps():
            di = self._session.display_index_for_uid(st.page_uid)
            pn = (di + 1) if di is not None else st.spec.placement.page_number
            _push(
                "stamp",
                pn,
                _stamp_display_label(st.spec, self._lang),
                st.uid,
                self._meta_tags(st.locked, st.group_id),
            )
        for red in self._session.all_redactions():
            di = self._session.display_index_for_uid(red.page_uid)
            pn = (di + 1) if di is not None else red.spec.page_number
            _push(
                "redaction",
                pn,
                red.spec.overlay_text or "REDACT",
                red.uid,
                self._meta_tags(red.locked, red.group_id),
            )
        for fo in self._session.all_flattened_overlays():
            di = self._session.display_index_for_uid(fo.page_uid)
            pn = (di + 1) if di is not None else 1
            _push("flattened", pn, f"{fo.kind} #{fo.uid}", fo.uid, " [FLAT]")

    def _on_objects_list_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, uid = data
        if kind == "flattened":
            return
        entry = self._session._lookup_entry(kind, uid)
        if entry is not None:
            di = self._session.display_index_for_uid(entry.page_uid)
            if di is not None and di != self._current_page_index:
                self.go_to_page(di)
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlay(kind, uid)

    def _on_inline_text_changed(self, uid: int, plain: str, html: str) -> None:
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        updated = replace(entry.spec, text=plain, rich_html=html)
        self._session.update_annotation(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_annotation_overlay(uid, updated)
        self._update_save_button_label()

    def _on_pick_annot_underline_color(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        uid = self._editing_target[1]
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        cur = entry.spec.underline_color or entry.spec.color

        def _picked(rgb: tuple[float, float, float]) -> None:
            fmt = QTextCharFormat()
            fmt.setFontUnderline(True)
            fmt.setUnderlineColor(QColor.fromRgbF(rgb[0], rgb[1], rgb[2]))
            res = self._canvas.apply_inline_char_format(fmt)
            if res is not None:
                return
            if self._annot_text_edit.textCursor().hasSelection():
                c = self._annot_text_edit.textCursor()
                c.mergeCharFormat(fmt)
                self._annot_text_edit.setTextCursor(c)
                updated = replace(
                    entry.spec,
                    text=self._annot_text_edit.toPlainText(),
                    rich_html=self._annot_text_edit.toHtml(),
                )
            else:
                updated = replace(entry.spec, underline=True, underline_color=rgb)
            before = self._session.capture_snapshot()
            self._session.update_annotation(uid, updated)
            if entry.page_uid == self._current_page_uid():
                self._canvas.update_annotation_overlay(uid, updated)
            self._push_snapshot(before, "Set underline color")
            self._update_save_button_label()

        show_color_menu_with_recents(
            self._annot_underline_color_btn, cur, self._prefs, self._lang, _picked
        )

    def _update_edit_mode_ui(self) -> None:
        self._meas_edit_group.setVisible(False)
        self._annot_edit_group.setVisible(False)
        self._annot_label_style_group.setVisible(False)
        self._redact_edit_group.setVisible(False)
        self._props_empty_lbl.setVisible(False)
        if self._editing_target is None:
            title = self._t("viewer_props_title")
            self._props_title_label.setText(title)
            self._props_dock.setWindowTitle(title)
            self._edit_banner.setVisible(False)
            self._scale_group.setVisible(False)
            self._overlays_group.setVisible(False)
            is_stamp_mode = self._canvas.mode is ViewerMode.STAMP
            self._stamp_group.setVisible(is_stamp_mode)
            if not is_stamp_mode and self._selected_native_obj is None:
                self._props_empty_lbl.setVisible(True)
            return

        kind, uid = self._editing_target
        self._edit_banner.setVisible(True)
        # Focused properties view: hide unrelated panels while editing a specific element.
        self._scale_group.setVisible(False)
        self._stamp_group.setVisible(kind == "stamp")
        self._overlays_group.setVisible(False)
        badge = f"#{uid}"
        if kind == "stamp":
            title = self._t("viewer_props_edit_stamp")
            badge = f"#{uid} • {self._t('viewer_mode_stamp')}"
        elif kind == "measurement":
            title = self._t("viewer_props_edit_measurement")
            self._meas_edit_group.setVisible(True)
            m_entry = self._session.get_measurement(uid)
            m_lbl = (
                self._t(f"viewer_kind_{m_entry.spec.kind.value}")
                if m_entry is not None
                else "measure"
            )
            badge = f"#{uid} • {m_lbl}"
        elif kind == "annotation":
            title = self._t("viewer_annot_group")
            self._annot_edit_group.setVisible(True)
            a_entry = self._session.get_annotation(uid)
            show_ls = a_entry is not None and a_entry.spec.kind in (
                AnnotationKind.LINE,
                AnnotationKind.ARROW,
                AnnotationKind.POLYLINE,
                AnnotationKind.TEXT,
                AnnotationKind.CALLOUT,
            )
            self._annot_label_style_group.setVisible(show_ls)
            a_lbl = (
                self._t(f"viewer_kind_{a_entry.spec.kind.value}")
                if a_entry is not None
                else "annot"
            )
            badge = f"#{uid} • {a_lbl}"
        else:
            title = self._t("viewer_redact_group")
            self._redact_edit_group.setVisible(True)
            badge = f"#{uid} • {self._t('viewer_mode_redact')}"
        self._props_title_label.setText(title)
        self._props_dock.setWindowTitle(title)
        self._edit_banner_lbl.setText(badge)

    def _exit_edit_mode(self) -> None:
        self._editing_target = None
        self._update_edit_mode_ui()

    @staticmethod
    def _style_color_button(btn: QPushButton, rgb: tuple[float, float, float]) -> None:
        c = QColor.fromRgbF(rgb[0], rgb[1], rgb[2])
        lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
        fg = "#0F172A" if lum > 155 else "#FFFFFF"
        hx = c.name().upper()
        btn.setText(hx)
        btn.setStyleSheet(
            f"background-color: {hx}; color: {fg}; border: 1px solid #64748B; "
            f"border-radius: 4px; padding: 3px 8px; font-weight: 600;"
        )

    def _update_stamp_kind_ui(self) -> None:
        kind = self._stamp_kind_combo.currentData()
        is_preset = kind == StampKind.PRESET
        is_text = kind == StampKind.TEXT
        is_image = kind == StampKind.IMAGE
        self._stamp_preset_lbl.setVisible(is_preset)
        self._stamp_preset_combo.setVisible(is_preset)
        self._stamp_text_lbl.setVisible(is_text)
        self._stamp_text_edit.setVisible(is_text)
        self._stamp_image_lbl.setVisible(is_image)
        self._stamp_image_edit.setVisible(is_image)
        self._stamp_image_browse_btn.setVisible(is_image)
        self._stamp_color_lbl.setVisible(not is_image)
        self._stamp_color_btn.setVisible(not is_image)
        self._stamp_date_cb.setVisible(not is_image)
        self._stamp_signer_lbl.setVisible(not is_image)
        self._stamp_signer_edit.setVisible(not is_image)

    def _load_stamp_into_controls(self, spec: StampSpec) -> None:
        self._syncing_controls = True
        try:
            idx = self._stamp_kind_combo.findData(spec.kind)
            if idx >= 0:
                self._stamp_kind_combo.setCurrentIndex(idx)
            if spec.preset is not None:
                p_idx = self._stamp_preset_combo.findData(spec.preset)
                if p_idx >= 0:
                    self._stamp_preset_combo.setCurrentIndex(p_idx)
            base_color = spec.color
            if base_color is None and spec.preset is not None:
                base_color = get_preset_stamp_color(spec.preset)
            if base_color is None:
                base_color = (0.10, 0.25, 0.55)
            self._style_color_button(self._stamp_color_btn, base_color)
            self._stamp_recolor_cb.setChecked(spec.recolor is not None)
            if spec.recolor is not None:
                self._stamp_recolor_rgb = spec.recolor
            self._style_color_button(self._stamp_recolor_btn, self._stamp_recolor_rgb)
            has_rep = spec.replace_from_color is not None and spec.replace_to_color is not None
            self._stamp_replace_cb.setChecked(has_rep)
            if spec.replace_from_color is not None:
                self._stamp_replace_from_rgb = spec.replace_from_color
            if spec.replace_to_color is not None:
                self._stamp_replace_to_rgb = spec.replace_to_color
            self._style_color_button(self._stamp_replace_from_btn, self._stamp_replace_from_rgb)
            self._style_color_button(self._stamp_replace_to_btn, self._stamp_replace_to_rgb)
            self._stamp_replace_tol_spin.setValue(round(spec.replace_tolerance * 100))
            self._stamp_text_edit.setText(spec.text or "")
            self._stamp_image_edit.setText(str(spec.image_path) if spec.image_path else "")
            self._stamp_date_cb.setChecked(spec.include_date)
            self._stamp_signer_edit.setText(spec.signer or "")
            self._stamp_width_spin.setValue(float(spec.placement.width))
            self._stamp_height_spin.setValue(float(spec.placement.height))
            self._stamp_rot_spin.setValue(float(spec.placement.rotation))
            self._stamp_opacity_spin.setValue(round(spec.placement.opacity * 100))
            self._stamp_as_annot_cb.setChecked(spec.as_annotation)
            self._update_stamp_kind_ui()
        finally:
            self._syncing_controls = False

    def _load_measurement_into_controls(
        self, spec: MeasurementSpec, uses_default_scale: bool = True
    ) -> None:
        self._syncing_controls = True
        try:
            u_idx = self._meas_unit_combo.findData(spec.unit)
            if u_idx >= 0:
                self._meas_unit_combo.setCurrentIndex(u_idx)

            # Sync measurement scale combo
            matched = False
            if spec.calibration.scale_ratio is not None:
                for i in range(self._meas_scale_combo.count()):
                    d = self._meas_scale_combo.itemData(i)
                    if isinstance(d, (int, float)) and abs(d - spec.calibration.scale_ratio) < 1e-6:
                        self._meas_scale_combo.setCurrentIndex(i)
                        matched = True
                        break
            if not matched:
                self._meas_scale_combo.setCurrentIndex(self._meas_scale_combo.count() - 1)

            self._meas_comment_edit.setText(spec.comment or "")
            self._style_color_button(self._meas_color_btn, spec.color)
            self._meas_width_spin.setValue(float(spec.line_width))
            self._meas_opacity_spin.setValue(round(spec.opacity * 100))
            ls_idx = self._meas_line_style_combo.findData(spec.line_style)
            if ls_idx >= 0:
                self._meas_line_style_combo.setCurrentIndex(ls_idx)
            cap_idx = self._meas_end_cap_combo.findData(spec.end_cap)
            if cap_idx >= 0:
                self._meas_end_cap_combo.setCurrentIndex(cap_idx)
            self._meas_independent_cb.setChecked(not uses_default_scale)

            supports_len = spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE)
            self._meas_cat_length.setVisible(supports_len)
            self._meas_ref_lbl.setVisible(supports_len)
            self._meas_ref_spin.setVisible(supports_len)
            self._meas_apply_scale_btn.setVisible(supports_len)
            _set_form_row_visible(
                self._meas_vis_form,
                self._meas_end_cap_combo,
                supports_len,
                self._meas_end_cap_lbl,
            )
            if supports_len:
                val = evaluate_measurement(spec)
                self._meas_ref_spin.setValue(max(0.001, val.value_in_unit))
                self._meas_ref_spin.setSuffix(f" {spec.unit.value}")
                self._meas_exact_length_spin.setValue(max(0.001, val.value_in_unit))
                self._meas_exact_length_spin.setSuffix(f" {spec.unit.value}")

            self._meas_label_style_group.set_mode("measurement")
            self._meas_label_style_group.load_style(spec.label_style, line_color=spec.color)
        finally:
            self._syncing_controls = False

    def _format_annotation_length(self, spec: AnnotationSpec) -> str:
        """Compute live calibrated length readout for linear annotations using active scale."""
        if len(spec.points) < 2:
            return "—"
        cal = self._session.default_calibration
        unit = self._session.unit
        kind = MeasurementKind.DISTANCE if len(spec.points) == 2 else MeasurementKind.POLYLINE
        val = evaluate_measurement(
            MeasurementSpec(
                page_number=spec.page_number,
                kind=kind,
                points=spec.points,
                unit=unit,
                calibration=cal,
            )
        )
        return f"{val.formatted} ({cal.label})"

    def _refresh_active_annot_length(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        entry = self._session.get_annotation(self._editing_target[1])
        if entry is None:
            return
        if entry.spec.kind in (
            AnnotationKind.LINE,
            AnnotationKind.POLYLINE,
            AnnotationKind.ARROW,
        ):
            self._annot_length_value_lbl.setText(self._format_annotation_length(entry.spec))

    def _load_annotation_into_controls(self, spec: AnnotationSpec) -> None:
        self._syncing_controls = True
        try:
            is_text = spec.kind in (
                AnnotationKind.TEXT,
                AnnotationKind.TYPEWRITER,
                AnnotationKind.CALLOUT,
            )
            is_text_box = spec.kind in (AnnotationKind.TEXT, AnnotationKind.CALLOUT)
            is_note = spec.kind is AnnotationKind.NOTE
            is_line = spec.kind in (
                AnnotationKind.ARROW,
                AnnotationKind.LINE,
                AnnotationKind.POLYLINE,
            )
            is_shape = spec.kind in (
                AnnotationKind.RECT,
                AnnotationKind.ELLIPSE,
                AnnotationKind.POLYGON,
                AnnotationKind.CLOUD,
            )
            is_highlight = spec.kind is AnnotationKind.HIGHLIGHT
            is_pencil = spec.kind is AnnotationKind.PENCIL
            is_markup = spec.kind in (AnnotationKind.UNDERLINE, AnnotationKind.STRIKETHROUGH)
            can_save_custom = spec.kind in (
                AnnotationKind.RECT,
                AnnotationKind.POLYGON,
                AnnotationKind.CLOUD,
                AnnotationKind.POLYLINE,
            )

            _set_form_row_visible(
                self._annot_form,
                self._annot_length_value_lbl,
                is_line and len(spec.points) >= 2,
                self._annot_length_lbl,
            )
            if is_line and len(spec.points) >= 2:
                self._annot_length_value_lbl.setText(self._format_annotation_length(spec))

            show_text_input = is_text or is_note or is_line
            _set_form_row_visible(
                self._annot_form,
                self._annot_text_edit,
                show_text_input,
                self._annot_text_lbl,
            )
            self._annot_text_lbl.setText(
                self._t("viewer_label_caption" if is_line else "viewer_annot_text")
            )
            self._annot_text_edit.setFixedHeight(52 if is_line else 78)

            _set_form_row_visible(
                self._annot_form,
                self._annot_font_family_combo,
                is_text,
                self._annot_font_family_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_font_spin,
                is_text,
                self._annot_font_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_style_row,
                is_text,
                self._annot_style_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_align_combo,
                is_text,
                self._annot_align_lbl,
            )
            self._annot_text_color_lbl.setText(
                self._t("viewer_annot_text_color" if is_text else "viewer_annot_line_color")
            )
            self._style_color_button(self._annot_text_color_btn, spec.color)
            if spec.fill_color is not None:
                self._style_color_button(self._annot_bg_color_btn, spec.fill_color)
            _set_form_row_visible(
                self._annot_form,
                self._annot_text_color_btn,
                not is_highlight,
                self._annot_text_color_lbl,
            )
            show_bg_color = (
                (is_text and spec.kind is not AnnotationKind.TYPEWRITER)
                or is_shape
                or is_highlight
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_bg_color_btn,
                show_bg_color,
                self._annot_bg_color_lbl,
            )
            show_bg_opacity = (
                (is_text and spec.kind is not AnnotationKind.TYPEWRITER) or is_shape
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_bg_opacity_spin,
                show_bg_opacity,
                self._annot_bg_opacity_lbl,
            )
            show_lw = is_line or is_shape or is_highlight or is_pencil or is_markup or is_text
            _set_form_row_visible(
                self._annot_form,
                self._annot_line_width_spin,
                show_lw,
                self._annot_line_width_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_line_style_combo,
                is_line or is_shape,
                self._annot_line_style_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_start_cap_combo,
                is_line,
                self._annot_start_cap_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_end_cap_combo,
                is_line,
                self._annot_end_cap_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_rot_spin,
                is_text or is_shape,
                self._annot_rot_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_w_spin,
                is_text or is_shape,
                self._annot_w_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_h_spin,
                is_text or is_shape,
                self._annot_h_lbl,
            )
            _set_form_row_visible(
                self._annot_form,
                self._annot_save_custom_btn,
                can_save_custom,
            )

            self._annot_text_edit.setText(spec.text)
            fi = self._annot_font_family_combo.findData(spec.font_family)
            if fi >= 0:
                self._annot_font_family_combo.setCurrentIndex(fi)
            self._annot_font_spin.setValue(float(spec.font_size))
            self._annot_bold_btn.setChecked(spec.bold)
            self._annot_italic_btn.setChecked(spec.italic)
            self._annot_underline_btn.setChecked(spec.underline)
            ai = self._annot_align_combo.findData(spec.text_align)
            if ai >= 0:
                self._annot_align_combo.setCurrentIndex(ai)
            ls_i = self._annot_line_style_combo.findData(spec.line_style)
            if ls_i >= 0:
                self._annot_line_style_combo.setCurrentIndex(ls_i)
            if is_line:
                eff_start, eff_end = effective_line_caps(spec)
                sc_i = self._annot_start_cap_combo.findData(eff_start)
                if sc_i >= 0:
                    self._annot_start_cap_combo.setCurrentIndex(sc_i)
                ec_i = self._annot_end_cap_combo.findData(eff_end)
                if ec_i >= 0:
                    self._annot_end_cap_combo.setCurrentIndex(ec_i)
            self._annot_rot_spin.setValue(float(spec.rotation))
            self._annot_w_spin.setValue(max(4.0, float(spec.width)))
            self._annot_h_spin.setValue(max(4.0, float(spec.height)))
            self._annot_bg_opacity_spin.setValue(round(spec.bg_opacity * 100))
            self._annot_line_width_spin.setValue(float(spec.line_width))
            self._annot_opacity_spin.setValue(round(spec.opacity * 100))

            if is_line:
                self._annot_label_style_group.set_mode("line_caption")
                self._annot_label_style_group.load_style(spec.label_style, line_color=spec.color)
                self._annot_label_style_group.setVisible(True)
            elif is_text_box:
                self._annot_label_style_group.set_mode("text_box")
                self._annot_label_style_group.load_style(spec.label_style, line_color=spec.color)
                self._annot_label_style_group.setVisible(True)
            else:
                self._annot_label_style_group.setVisible(False)
        finally:
            self._syncing_controls = False

    def _load_redaction_into_controls(self, spec: RedactionBox) -> None:
        self._syncing_controls = True
        try:
            self._redact_overlay_edit.setText(spec.overlay_text or "")
            self._style_color_button(self._redact_fill_color_btn, spec.fill_color)
        finally:
            self._syncing_controls = False

    def _on_zoom_changed(self, factor: float) -> None:
        pct = round(factor * 100)
        self._zoom_label.setText(f"{pct}%")
        slider_pos = round(1000.0 * math.log(max(0.1, min(64.0, factor)) / 0.1) / math.log(640.0))
        self._zoom_slider.blockSignals(True)
        self._zoom_slider.setValue(max(0, min(1000, slider_pos)))
        self._zoom_slider.blockSignals(False)
        for combo in self._synced_zoom_combos:
            combo.blockSignals(True)
            combo.setCurrentText(f"{pct}%")
            le = combo.lineEdit()
            if le is not None:
                le.setCursorPosition(0)
                le.deselect()
            combo.blockSignals(False)

    def _on_zoom_slider_changed(self, value: int) -> None:
        interactive = self._zoom_slider.isSliderDown()
        factor = 0.1 * (640.0 ** (max(0, min(1000, value)) / 1000.0))
        self._canvas.zoom_at(factor, None, interactive=interactive)

    def _on_zoom_combo_text_entered(self, combo: QComboBox) -> None:
        raw = combo.currentText().strip().replace("%", "").replace(",", ".")
        try:
            pct = float(raw)
        except ValueError:
            return
        if pct > 0.0:
            self._canvas.set_zoom(max(0.05, min(64.0, pct / 100.0)))

    def _on_synced_zoom_combo_changed(self, combo: QComboBox) -> None:
        data = combo.currentData()
        if isinstance(data, (int, float)):
            self._canvas.set_zoom(float(data))

    def _on_home_zoom_combo_changed(self, _index: int) -> None:
        self._on_synced_zoom_combo_changed(self._home_zoom_combo)

    def _on_cursor_coords_changed(self, x_pt: float, y_pt: float) -> None:
        mm_x = x_pt * 25.4 / 72.0
        mm_y = y_pt * 25.4 / 72.0
        self._cursor_coords_lbl.setText(f"X: {mm_x:.1f} mm  Y: {mm_y:.1f} mm")

    def _show_bookmarks_tab(self) -> None:
        self.set_thumbnails_visible(True)
        self._left_tabs.setCurrentIndex(1)

    def flatten_selected_element(self) -> bool:
        """Flatten the currently selected measurement, stamp, or annotation into the page."""
        keys = self._canvas.selected_overlay_keys()
        if not keys and self._editing_target is not None:
            keys = [self._editing_target]
        flattenable = [(k, u) for k, u in keys if k in ("measurement", "stamp", "annotation")]
        if not flattenable:
            return False
        before = self._session.capture_snapshot()
        count = 0
        for kind, uid in flattenable:
            if self._session.flatten_element(kind, uid):
                count += 1
        if count == 0:
            return False
        self._editing_target = None
        self._push_snapshot(before, "Flatten element")
        self._reload_current_page_overlays()
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return True

    def set_experimental_native_enabled(self, enabled: bool) -> None:
        """Enable or disable experimental native PDF object detection/editing."""
        self._experimental_native_enabled = bool(enabled)
        if not self._experimental_native_enabled:
            self.clear_detected_native_objects()
            if self._canvas.mode in (
                ViewerMode.DETECT_TEXT_AREA,
                ViewerMode.DETECT_OBJECTS_AREA,
            ):
                self.set_mode(ViewerMode.SELECT)

    def _refresh_native_area_hint(self) -> None:
        if not hasattr(self, "_native_hint_lbl"):
            return
        mode = self._canvas.mode
        if mode is ViewerMode.DETECT_TEXT_AREA:
            self._native_hint_lbl.setText(self._t("native_area_text_hint"))
            self._native_hint_lbl.setVisible(True)
        elif mode is ViewerMode.DETECT_OBJECTS_AREA:
            self._native_hint_lbl.setText(self._t("native_area_objects_hint"))
            self._native_hint_lbl.setVisible(True)
        else:
            self._native_hint_lbl.setVisible(False)

    def clear_detected_native_objects(self) -> None:
        """Clear detected area overlays, selection, and hide the native inspector."""
        self._native_text_mode = False
        self._native_objects_mode = False
        self._native_text_btn.blockSignals(True)
        self._native_objects_btn.blockSignals(True)
        self._native_text_btn.setChecked(False)
        self._native_objects_btn.setChecked(False)
        self._native_text_btn.blockSignals(False)
        self._native_objects_btn.blockSignals(False)
        self._detected_native_objs = []
        self._selected_native_obj = None
        self._last_native_clip_rect = None
        self._native_count_lbl.setText("0")
        self._native_edit_group.setVisible(False)
        self._canvas.clear_native_objects()
        self._refresh_native_area_hint()

    def _on_native_mode_toggled(self, which: str, checked: bool) -> None:
        if checked and not self._experimental_native_enabled:
            self._experimental_native_enabled = True
        if checked:
            if which == "text":
                self._native_text_mode = True
                self._native_objects_mode = False
                self._native_objects_btn.blockSignals(True)
                self._native_objects_btn.setChecked(False)
                self._native_objects_btn.blockSignals(False)
                self.set_mode(ViewerMode.DETECT_TEXT_AREA)
            else:
                self._native_objects_mode = True
                self._native_text_mode = False
                self._native_text_btn.blockSignals(True)
                self._native_text_btn.setChecked(False)
                self._native_text_btn.blockSignals(False)
                self.set_mode(ViewerMode.DETECT_OBJECTS_AREA)
            # Do NOT dump whole-page overlays; wait for user to drag a rectangle.
            self._detected_native_objs = []
            self._selected_native_obj = None
            self._last_native_clip_rect = None
            self._native_edit_group.setVisible(False)
            self._canvas.clear_native_objects()
            self._refresh_native_area_hint()
        else:
            if which == "text":
                self._native_text_mode = False
            else:
                self._native_objects_mode = False
            if self._canvas.mode in (
                ViewerMode.DETECT_TEXT_AREA,
                ViewerMode.DETECT_OBJECTS_AREA,
            ):
                self.set_mode(ViewerMode.SELECT)
            self._refresh_native_area_hint()

    def _on_native_area_cancelled(self) -> None:
        self._native_text_mode = False
        self._native_objects_mode = False
        self._native_text_btn.blockSignals(True)
        self._native_objects_btn.blockSignals(True)
        self._native_text_btn.setChecked(False)
        self._native_objects_btn.setChecked(False)
        self._native_text_btn.blockSignals(False)
        self._native_objects_btn.blockSignals(False)
        self.set_mode(ViewerMode.SELECT)

    def detect_native_in_area(
        self,
        clip_rect: tuple[float, float, float, float],
        *,
        mode: ViewerMode | None = None,
    ) -> list[NativePdfObject]:
        """Detect native PDF text or objects strictly within ``clip_rect`` on the active page."""
        if self._session.page_count == 0:
            return []
        active_mode = mode or self._canvas.mode
        include_text = active_mode is ViewerMode.DETECT_TEXT_AREA
        include_objects = active_mode is ViewerMode.DETECT_OBJECTS_AREA
        if not include_text and not include_objects:
            include_text = True
            include_objects = True
        page = self._session.get_pymupdf_page(self._current_page_index)
        page_uid = self._session.page_uid_at(self._current_page_index)
        objs = detect_native_page_objects(
            page,
            page_number=self._current_page_index + 1,
            include_text=include_text,
            include_annotations=include_objects,
            include_images=include_objects,
            include_vectors=include_objects,
            clip_rect=clip_rect,
        )
        self._last_native_clip_rect = clip_rect
        self._detected_native_objs = objs
        self._canvas.set_native_objects(
            objs,
            self._session.native_edits_for_page(page_uid),
            region_rect=clip_rect,
        )
        self.set_mode(ViewerMode.SELECT)
        if objs:
            self._native_count_lbl.setText(self._format_native_summary(objs))
            self._native_convert_all_btn.setEnabled(True)
            self._on_native_object_selected(objs[0])
            first_item = self._canvas._native_items.get(objs[0].obj_id)
            if first_item is not None:
                first_item.setSelected(True)
            self._canvas.show_hud(
                QPointF(clip_rect[0], clip_rect[1]),
                self._t("native_area_found_hud").format(count=len(objs)),
            )
        else:
            self._selected_native_obj = None
            self._native_count_lbl.setText("0")
            self._native_edit_group.setVisible(False)
            self._canvas.show_hud(
                QPointF(
                    0.5 * (clip_rect[0] + clip_rect[2]),
                    0.5 * (clip_rect[1] + clip_rect[3]),
                ),
                self._t("native_area_empty_hud"),
            )
        return objs

    def _on_native_area_selected(self, mode: object, rect: object) -> None:
        if not isinstance(rect, tuple) or len(rect) != 4:
            return
        clip = (float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
        vm = mode if isinstance(mode, ViewerMode) else None
        self.detect_native_in_area(clip, mode=vm)

    @staticmethod
    def _format_native_summary(objs: Sequence[NativePdfObject]) -> str:
        counts: dict[str, int] = {}
        for o in objs:
            key = o.kind.value.upper()
            counts[key] = counts.get(key, 0) + 1
        parts = ", ".join(f"{n} {k}" for k, n in counts.items())
        return f"{len(objs)} ({parts})"

    def _on_native_object_selected(self, obj: object) -> None:
        if not isinstance(obj, NativePdfObject):
            return
        self._selected_native_obj = obj
        page_uid = self._current_page_uid()
        existing = self._session.native_edits_for_page(page_uid).get(obj.obj_id)
        if obj.kind is NativeObjectKind.VECTOR and obj.shape_kind:
            self._native_kind_lbl.setText(f"{obj.kind.value.upper()} ({obj.shape_kind.upper()})")
        elif obj.kind is NativeObjectKind.ANNOTATION and obj.annot_subtype:
            self._native_kind_lbl.setText(f"{obj.kind.value.upper()} ({obj.annot_subtype})")
        else:
            self._native_kind_lbl.setText(obj.kind.value.upper())
        if self._detected_native_objs:
            self._native_count_lbl.setText(self._format_native_summary(self._detected_native_objs))
        shown_text = (
            existing.new_text
            if (existing is not None and existing.new_text is not None)
            else obj.text
        )
        self._native_text_edit.setPlainText(shown_text)
        self._native_font_spin.setValue(
            existing.font_size if existing is not None else max(5.0, obj.font_size)
        )
        is_text_like = obj.kind in (NativeObjectKind.TEXT, NativeObjectKind.ANNOTATION)
        self._native_text_edit.setEnabled(is_text_like)
        self._native_font_spin.setEnabled(obj.kind is NativeObjectKind.TEXT)
        self._native_convert_all_btn.setEnabled(bool(self._detected_native_objs))
        self._native_delete_btn.setEnabled(True)
        self._native_edit_group.setVisible(True)
        self.set_properties_visible(True)

    def _on_native_object_changed(self, edit: object) -> None:
        if not isinstance(edit, NativeObjectEdit) or self._session.page_count == 0:
            return
        before = self._session.capture_snapshot()
        self._session.set_native_edit(self._current_page_uid(), edit)
        self._push_snapshot(before, "Move native object")
        self._update_save_button_label()

    def _on_native_object_convert(self, obj: object) -> None:
        if isinstance(obj, NativePdfObject):
            self.clone_native_object_as_overlay(obj)

    def _on_native_object_context_menu(self, global_pos: object, obj: object) -> None:
        if not isinstance(global_pos, QPoint) or not isinstance(obj, NativePdfObject):
            return
        menu = QMenu(self)
        act_one = menu.addAction(self._t("native_convert_selected_btn"))
        act_one.triggered.connect(lambda: self.clone_native_object_as_overlay(obj))
        if len(self._detected_native_objs) > 1:
            act_all = menu.addAction(self._t("native_convert_all_btn"))
            act_all.triggered.connect(lambda: self.convert_native_objects_to_editable())
        act_clip = menu.addAction(self._t("native_apply_btn"))
        act_clip.triggered.connect(lambda: self.copy_native_object_to_clipboard(obj))
        menu.addSeparator()
        act_clear = menu.addAction(self._t("native_clear_detected_btn"))
        act_clear.triggered.connect(self.clear_detected_native_objects)
        menu.exec(global_pos)

    def copy_native_object_to_clipboard(self, obj: NativePdfObject | None = None) -> bool:
        """Copy detected native PDF text or extracted image to the system clipboard."""
        target = obj if obj is not None else self._selected_native_obj
        if target is None:
            return False
        cb = QApplication.clipboard()
        if cb is None:
            return False
        if target.kind in (NativeObjectKind.TEXT, NativeObjectKind.ANNOTATION):
            txt = target.text or self._native_text_edit.toPlainText()
            if not txt:
                return False
            cb.setText(txt)
        elif target.kind is NativeObjectKind.IMAGE and self._session.doc:
            try:
                from PySide6.QtGui import QImage as _QImg

                page = (
                    self._session.get_pymupdf_page(self._current_page_index)
                    if self._session.page_count > 0
                    else None
                )
                raw = extract_native_image_png(
                    self._session.doc,
                    target.image_xref,
                    page=page,
                    fallback_rect=target.rect,
                )
                if not raw:
                    return False
                qimg = _QImg.fromData(raw)
                if qimg.isNull():
                    return False
                cb.setImage(qimg)
            except Exception:
                return False
        else:
            x0, y0, x1, y1 = target.rect
            cb.setText(f"[{target.kind.value}] ({x0:.1f}, {y0:.1f}) - ({x1:.1f}, {y1:.1f})")
        self._canvas.show_hud(
            QPointF(target.rect[0], target.rect[1]),
            self._t("native_copied_hud"),
        )
        return True

    def _build_editable_from_native(
        self,
        target: NativePdfObject,
    ) -> tuple[str, AnnotationSpec | StampSpec] | None:
        """Convert a detected ``NativePdfObject`` into an editable AnnotationSpec or StampSpec."""
        if self._session.page_count == 0:
            return None
        x0, y0, x1, y1 = target.rect
        page_num = self._current_page_index + 1

        if target.kind is NativeObjectKind.TEXT:
            w = max(12.0, x1 - x0)
            h = max(10.0, y1 - y0)
            return (
                "annotation",
                AnnotationSpec(
                    page_number=page_num,
                    kind=AnnotationKind.TEXT,
                    x=x0,
                    y=y0,
                    width=w,
                    height=h,
                    text=target.text or "",
                    font_size=max(5.0, float(target.font_size)),
                    bold=bool(target.bold),
                    italic=bool(target.italic),
                    color=target.color,
                    bg_opacity=0.0,
                ),
            )

        if target.kind is NativeObjectKind.ANNOTATION:
            is_sticky = target.annot_subtype.lower() == "text"
            w = max(120.0 if is_sticky else 16.0, x1 - x0)
            h = max(32.0 if is_sticky else 14.0, y1 - y0)
            if target.text:
                text_color = (0.12, 0.12, 0.15) if is_sticky else target.color
                fill_col = (
                    (target.fill_color or target.color) if is_sticky else target.fill_color
                )
                return (
                    "annotation",
                    AnnotationSpec(
                        page_number=page_num,
                        kind=AnnotationKind.TEXT,
                        x=x0,
                        y=y0,
                        width=w,
                        height=h,
                        text=target.text,
                        font_size=max(8.0, float(target.font_size)),
                        color=text_color,
                        fill_color=fill_col,
                        bg_opacity=0.88 if fill_col is not None else 0.0,
                    ),
                )
            return (
                "annotation",
                AnnotationSpec(
                    page_number=page_num,
                    kind=AnnotationKind.RECT,
                    x=x0,
                    y=y0,
                    width=w,
                    height=h,
                    text="",
                    color=target.color,
                    fill_color=target.fill_color,
                    bg_opacity=0.35 if target.fill_color is not None else 0.0,
                    line_width=max(1.0, float(target.line_width)),
                ),
            )

        if target.kind is NativeObjectKind.IMAGE and self._session.doc is not None:
            page = self._session.get_pymupdf_page(self._current_page_index)
            png_bytes = extract_native_image_png(
                self._session.doc,
                target.image_xref,
                page=page,
                fallback_rect=target.rect,
            )
            if not png_bytes:
                return None
            img_path = self._session.store_clipboard_image(png_bytes)
            w = max(8.0, x1 - x0)
            h = max(8.0, y1 - y0)
            return (
                "stamp",
                StampSpec(
                    kind=StampKind.IMAGE,
                    image_path=img_path,
                    placement=StampPlacement(
                        page_number=page_num,
                        x=x0,
                        y=y0,
                        width=w,
                        height=h,
                        opacity=1.0,
                    ),
                ),
            )

        if target.kind is NativeObjectKind.VECTOR:
            w = max(4.0, x1 - x0)
            h = max(4.0, y1 - y0)
            lw = max(0.5, float(target.line_width))
            pts = tuple(Point2D(float(px), float(py)) for px, py in target.points)
            fill_bg_op = (
                (float(target.fill_opacity) if target.fill_opacity is not None else 1.0)
                if target.fill_color is not None
                else 0.0
            )
            if target.shape_kind == "line" and len(pts) == 2:
                return (
                    "annotation",
                    AnnotationSpec(
                        page_number=page_num,
                        kind=AnnotationKind.LINE,
                        x=x0,
                        y=y0,
                        width=w,
                        height=h,
                        points=pts,
                        color=target.color,
                        line_width=lw,
                    ),
                )
            if target.shape_kind == "polyline" and len(pts) >= 2:
                return (
                    "annotation",
                    AnnotationSpec(
                        page_number=page_num,
                        kind=AnnotationKind.POLYLINE,
                        x=x0,
                        y=y0,
                        width=w,
                        height=h,
                        points=pts,
                        color=target.color,
                        line_width=lw,
                    ),
                )
            if target.shape_kind == "polygon" and len(pts) >= 3:
                return (
                    "annotation",
                    AnnotationSpec(
                        page_number=page_num,
                        kind=AnnotationKind.POLYGON,
                        x=x0,
                        y=y0,
                        width=w,
                        height=h,
                        points=pts,
                        color=target.color,
                        fill_color=target.fill_color,
                        bg_opacity=fill_bg_op,
                        line_width=lw,
                    ),
                )
            return (
                "annotation",
                AnnotationSpec(
                    page_number=page_num,
                    kind=AnnotationKind.RECT,
                    x=x0,
                    y=y0,
                    width=w,
                    height=h,
                    color=target.color,
                    fill_color=target.fill_color,
                    bg_opacity=fill_bg_op,
                    line_width=lw,
                ),
            )
        return None

    def convert_native_objects_to_editable(
        self,
        objects: Sequence[NativePdfObject] | None = None,
        *,
        clear_detected: bool = True,
    ) -> list[tuple[str, int]]:
        """Convert detected native PDF objects into real editable Pedro-Editor overlays."""
        targets = list(objects) if objects is not None else list(self._detected_native_objs)
        if not targets or self._session.page_count == 0:
            return []
        built: list[tuple[str, AnnotationSpec | StampSpec]] = []
        for obj in targets:
            spec_pair = self._build_editable_from_native(obj)
            if spec_pair is not None:
                built.append(spec_pair)
        if not built:
            return []

        before = self._session.capture_snapshot()
        page_uid = self._session.page_uid_at(self._current_page_index)
        created_keys: list[tuple[str, int]] = []
        for kind, spec in built:
            if kind == "annotation" and isinstance(spec, AnnotationSpec):
                entry_a = self._session.add_annotation(page_uid, spec)
                created_keys.append(("annotation", entry_a.uid))
            elif kind == "stamp" and isinstance(spec, StampSpec):
                entry_s = self._session.add_stamp(page_uid, spec)
                created_keys.append(("stamp", entry_s.uid))
        if not created_keys:
            return []

        self._push_snapshot(before, "Convert detected PDF objects")
        if clear_detected:
            self.clear_detected_native_objects()
        self._reload_current_page_overlays()
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlays(created_keys)
        self._sync_properties_target(created_keys[0][0], created_keys[0][1], open_dock=True)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

        first_rect = targets[0].rect
        hud_msg = (
            self._t("native_cloned_hud")
            if len(created_keys) == 1
            else self._t("native_cloned_many_hud").format(count=len(created_keys))
        )
        self._canvas.show_hud(QPointF(first_rect[0], first_rect[1]), hud_msg)
        return created_keys

    def clone_native_object_as_overlay(self, obj: NativePdfObject | None = None) -> int | None:
        """Clone a single detected native PDF object into an editable Pedro-Editor overlay."""
        target = obj if obj is not None else self._selected_native_obj
        if target is None or self._session.page_count == 0:
            return None
        created = self.convert_native_objects_to_editable([target], clear_detected=True)
        return created[0][1] if created else None

    def _on_apply_native_edit(self) -> None:
        self.copy_native_object_to_clipboard()

    def _on_delete_native_object(self) -> None:
        self.clone_native_object_as_overlay()

    def _on_restore_native_object(self) -> None:
        self.clear_detected_native_objects()

    def new_blank_document(
        self,
        width_pt: float = 595.28,
        height_pt: float = 841.89,
        page_count: int = 1,
    ) -> Path:
        """Create and open a new blank PDF document in a fresh editor tab."""
        if self._session.path is not None:
            self._save_active_tab_state()
            fresh_stack = QUndoStack(self)
            self._wire_undo_stack(fresh_stack)
            fresh = _DocTabState(session=DocumentSession(), undo_stack=fresh_stack)
            self._doc_tabs.append(fresh)
            self._bind_active_tab_state(len(self._doc_tabs) - 1)
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._bookmarks_list.clear()
        self._tile_cache.clear()
        self._undo_stack.clear()
        self._editing_target = None

        path = self._session.open_new_blank(
            width_pt=width_pt,
            height_pt=height_pt,
            page_count=page_count,
            title=self._t("bs_new_doc_default_name"),
        )
        self._current_page_index = 0
        self._sync_scale_controls(self._session.default_calibration)
        self._canvas.set_calibration(self._session.default_calibration)
        self._canvas.set_unit(self._session.unit)
        self._refresh_thumbnails()
        self._refresh_bookmarks_list()
        self._load_current_page()
        self._canvas.fit_page()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_doc_info()
        self._refresh_overlays_list()
        self._sync_doc_tab_bar_labels()
        self.document_opened.emit(path)
        return path

    def prepare_processing_source(self) -> tuple[Path, Path | None] | None:
        """Return ``(pdf_path, optional_temp_snapshot)`` for PDF Processing Studio."""
        if self._session.path is None or self._session.page_count == 0:
            return None
        if not self._session.is_dirty:
            return (self._session.path, None)
        import tempfile

        fd, raw_tmp = tempfile.mkstemp(prefix="pedro_proc_snap_", suffix=".pdf")
        import os

        os.close(fd)
        snap = Path(raw_tmp)
        self._session.save_copy(snap, flatten=False, allow_overwrite=True)
        return (snap, snap)

    def document_properties_dict(self) -> dict[str, str]:
        """Return human-readable metadata dict for the Backstage Document Properties page."""
        if self._session.path is None or self._session.page_count == 0:
            return {}
        page = self._session.get_pymupdf_page(self._current_page_index)
        w_mm = page.rect.width * 25.4 / 72.0
        h_mm = page.rect.height * 25.4 / 72.0
        size_bytes = self._session.path.stat().st_size if self._session.path.is_file() else 0
        meta = (self._session.doc.metadata or {}) if self._session.doc is not None else {}
        overlays_summary = (
            f"{len(self._session.all_measurements())} / "
            f"{len(self._session.all_annotations())} / "
            f"{len(self._session.all_stamps())} / "
            f"{len(self._session.all_flattened_overlays())}"
        )
        size_str = (
            f"{size_bytes / 1024.0:.1f} KB"
            if size_bytes < 1_048_576
            else f"{size_bytes / 1_048_576.0:.2f} MB"
        )
        return {
            "file": self._session.path.name,
            "path": str(self._session.path),
            "size": size_str,
            "pages": str(self._session.page_count),
            "page_size": f"{w_mm:.1f} × {h_mm:.1f} mm",
            "scale": self._session.default_calibration.label,
            "title": str(meta.get("title", "") or "—"),
            "author": str(meta.get("author", "") or "—"),
            "overlays": overlays_summary,
        }

    def _on_open_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self._t("dialog_open_pdf"), "", self._t("filter_pdf")
        )
        if not path:
            return
        try:
            self.open_document(Path(path))
        except Exception as exc:
            self._emit_error(str(exc))

    def _on_save_clicked(self) -> None:
        if self._session.path is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, self._t("dialog_save_pdf"), "", self._t("filter_pdf")
        )
        if not path:
            return
        out_path = Path(path)
        do_flatten = self._flatten_save_cb.isChecked()
        self._start_worker(lambda: self.save_annotated_copy(out_path, flatten=do_flatten))

    def _on_scale_preset_changed(self, _index: int) -> None:
        if self._syncing_controls:
            return
        data = self._scale_combo.currentData()
        if isinstance(data, (int, float)):
            cal = ScaleCalibration.from_ratio(float(data))
            self.set_default_file_scale(cal, update_existing=True)

    def _on_set_default_scale_clicked(self) -> None:
        data = self._scale_combo.currentData()
        cal = (
            ScaleCalibration.from_ratio(float(data))
            if isinstance(data, (int, float))
            else self._session.default_calibration
        )
        self.set_default_file_scale(cal, update_existing=True)

    def _on_unit_changed(self, _index: int) -> None:
        if self._syncing_controls:
            return
        prev_target = self._editing_target
        unit = _coerce_enum(self._unit_combo.currentData(), MeasureUnit, self._session.unit)
        self._session.set_unit(unit)
        self._canvas.set_unit(unit)
        for meas in self._session.all_measurements():
            if meas.uses_default_scale and meas.spec.unit is not unit:
                self._session.update_measurement(meas.uid, replace(meas.spec, unit=unit))
        self._reload_current_page_overlays()
        if prev_target is not None:
            kind, uid = prev_target
            self._editing_target = prev_target
            self._canvas.select_overlay(kind, uid)
            if kind == "measurement":
                cur = self._session.get_measurement(uid)
                if cur is not None:
                    self._load_measurement_into_controls(cur.spec, cur.uses_default_scale)
            elif kind == "annotation":
                self._refresh_active_annot_length()
            self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._refresh_doc_info()

    def _on_calibration_segment_picked(self, p1: Point2D, p2: Point2D) -> None:
        length, ok = QInputDialog.getDouble(
            self,
            self._t("viewer_calibrate_dialog_title"),
            self._t("viewer_calibrate_dialog_prompt").format(unit=self._session.unit.value),
            1.0,
            0.0001,
            1_000_000.0,
            3,
        )
        if not ok:
            return
        try:
            cal = ScaleCalibration.from_reference_segment(p1, p2, length, self._session.unit)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self.set_default_file_scale(cal, update_existing=True)
        self.set_mode(ViewerMode.DISTANCE)

    def _on_canvas_measurement_created(self, spec: object) -> None:
        if not isinstance(spec, MeasurementSpec):
            return
        use_default = not self._new_meas_independent_cb.isChecked()
        if not use_default:
            ratio = self._independent_scale_combo.currentData()
            if isinstance(ratio, (int, float)):
                spec = replace(spec, calibration=ScaleCalibration.from_ratio(float(ratio)))
        uid = self.add_measurement(spec, uses_default_scale=use_default)
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlay("measurement", uid)

    def _on_meas_independent_toggled(self, checked: bool) -> None:
        if self._syncing_controls:
            return
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        before = self._session.capture_snapshot()
        new_uses_default = not checked
        new_spec = (
            replace(entry.spec, calibration=self._session.default_calibration)
            if new_uses_default
            else entry.spec
        )
        self._session.update_measurement(uid, new_spec, uses_default_scale=new_uses_default)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, new_spec)
        self._push_snapshot(before, "Toggle independent scale")
        self._refresh_overlays_list()
        self._update_save_button_label()

    def _on_meas_scale_preset_changed(self, _index: int) -> None:
        if self._syncing_controls:
            return
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        data = self._meas_scale_combo.currentData()
        if not isinstance(data, (int, float)):
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        cal = ScaleCalibration.from_ratio(float(data))
        if entry.uses_default_scale:
            self.set_default_file_scale(cal, update_existing=True)
        else:
            before = self._session.capture_snapshot()
            updated = replace(entry.spec, calibration=cal)
            self._session.update_measurement(uid, updated, uses_default_scale=False)
            if entry.page_uid == self._current_page_uid():
                self._canvas.update_measurement_overlay(uid, updated)
            self._push_snapshot(before, "Set independent measurement scale")
            self._load_measurement_into_controls(updated, False)
            self._refresh_overlays_list()
            self._update_save_button_label()

    def _on_apply_exact_length_clicked(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None or entry.spec.kind not in (
            MeasurementKind.DISTANCE,
            MeasurementKind.POLYLINE,
        ):
            return
        target_len = float(self._meas_exact_length_spin.value())
        try:
            resized = resize_measurement_to_length(entry.spec, target_len)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        before = self._session.capture_snapshot()
        self._session.update_measurement(uid, resized)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, resized)
        self._push_snapshot(before, "Resize measurement to length")
        self._load_measurement_into_controls(resized, entry.uses_default_scale)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def _on_canvas_measurement_preview(self, uid: int, preview_spec: object) -> None:
        if not isinstance(preview_spec, MeasurementSpec):
            return
        if self._editing_target != ("measurement", uid):
            return
        if preview_spec.kind not in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE):
            return
        val = evaluate_measurement(preview_spec)
        self._syncing_controls = True
        try:
            self._meas_exact_length_spin.setValue(max(0.001, val.value_in_unit))
        finally:
            self._syncing_controls = False

    def _on_pick_meas_color(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        entry = self._session.get_measurement(self._editing_target[1])
        if entry is None:
            return
        r, g, b = (round(c * 255) for c in entry.spec.color)
        chosen = QColorDialog.getColor(QColor(r, g, b), self)
        if chosen.isValid():
            self._apply_measurement_color((chosen.redF(), chosen.greenF(), chosen.blueF()))

    def _apply_measurement_color(self, rgb: tuple[float, float, float]) -> None:
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        updated = replace(entry.spec, color=rgb)
        self._session.update_measurement(uid, updated)
        self._style_color_button(self._meas_color_btn, rgb)
        self._meas_label_style_group.set_line_color(rgb)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, updated)
        self._update_save_button_label()

    def _on_pick_annot_text_color(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        entry = self._session.get_annotation(self._editing_target[1])
        if entry is None:
            return
        r, g, b = (round(c * 255) for c in entry.spec.color)
        chosen = QColorDialog.getColor(QColor(r, g, b), self)
        if chosen.isValid():
            self._apply_annotation_colors(color=(chosen.redF(), chosen.greenF(), chosen.blueF()))

    def _on_pick_annot_bg_color(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        entry = self._session.get_annotation(self._editing_target[1])
        if entry is None:
            return
        base = entry.spec.fill_color or (1.0, 1.0, 0.92)
        r, g, b = (round(c * 255) for c in base)
        chosen = QColorDialog.getColor(QColor(r, g, b), self)
        if chosen.isValid():
            self._apply_annotation_colors(
                fill_color=(chosen.redF(), chosen.greenF(), chosen.blueF())
            )

    def _apply_annotation_colors(
        self,
        *,
        color: tuple[float, float, float] | None = None,
        fill_color: tuple[float, float, float] | None = None,
    ) -> None:
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        uid = self._editing_target[1]
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        updated = replace(
            entry.spec,
            color=color if color is not None else entry.spec.color,
            fill_color=fill_color if fill_color is not None else entry.spec.fill_color,
        )
        self._session.update_annotation(uid, updated)
        if color is not None:
            self._style_color_button(self._annot_text_color_btn, color)
            self._annot_label_style_group.set_line_color(color)
        if fill_color is not None:
            self._style_color_button(self._annot_bg_color_btn, fill_color)
        if updated.kind is AnnotationKind.HIGHLIGHT:
            self._canvas.set_highlight_defaults(
                color=updated.fill_color,
                width=updated.line_width,
                opacity=updated.opacity,
            )
        else:
            self._canvas.update_tool_style_from_spec(updated)
            self._persist_tool_styles()
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_annotation_overlay(uid, updated)
        self._update_save_button_label()

    def _on_pick_redact_color(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "redaction":
            return
        entry = self._session.get_redaction(self._editing_target[1])
        if entry is None:
            return
        r, g, b = (round(c * 255) for c in entry.spec.fill_color)
        chosen = QColorDialog.getColor(QColor(r, g, b), self)
        if chosen.isValid():
            updated = replace(
                entry.spec, fill_color=(chosen.redF(), chosen.greenF(), chosen.blueF())
            )
            self._session.update_redaction(self._editing_target[1], updated)
            self._style_color_button(
                self._redact_fill_color_btn, (chosen.redF(), chosen.greenF(), chosen.blueF())
            )
            if entry.page_uid == self._current_page_uid():
                self._canvas.update_redaction_overlay(self._editing_target[1], updated)
            self._update_save_button_label()

    def _build_context_menu(self, keys: list[tuple[str, int]]) -> QMenu:
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        dark = self._dark_theme
        has_doc = self._session.page_count > 0

        act_props = menu.addAction(self._t("viewer_ctx_properties"))
        act_props.setIcon(get_icon("props_panel", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_props,
            bool(keys),
            self._t("viewer_ctx_properties"),
            "reason_no_selection",
        )
        if keys:
            k0, u0 = keys[0]
            act_props.triggered.connect(lambda: self.edit_element(k0, u0))

        menu.addSeparator()
        act_copy = menu.addAction(self._t("viewer_copy"))
        act_copy.setIcon(get_icon("copy", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_copy, bool(keys), self._t("viewer_copy"), "reason_no_selection"
        )
        act_copy.triggered.connect(self.copy_selected)

        can_paste = has_doc and self._has_pasteable_clipboard()
        paste_reason = "reason_no_document" if not has_doc else "reason_empty_clipboard"
        act_paste = menu.addAction(self._t("viewer_paste"))
        act_paste.setIcon(get_icon("paste", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_paste, can_paste, self._t("viewer_paste"), paste_reason
        )
        act_paste.triggered.connect(self.paste_from_clipboard)

        act_dup = menu.addAction(self._t("viewer_duplicate"))
        act_dup.setIcon(get_icon("duplicate", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_dup, bool(keys), self._t("viewer_duplicate"), "reason_no_selection"
        )
        act_dup.triggered.connect(self.duplicate_selected)

        menu.addSeparator()
        has_style_source = any(k in ("measurement", "annotation") for k, _u in keys)
        act_copy_style = menu.addAction(f"{self._t('viewer_copy_style')}\tCtrl+Shift+C")
        copy_style_reason = (
            "reason_no_selection" if not keys else "reason_no_style_source"
        )
        self._set_enabled_with_reason(
            act_copy_style,
            has_style_source,
            f"{self._t('viewer_copy_style')} (Ctrl+Shift+C)",
            copy_style_reason,
        )
        act_copy_style.triggered.connect(self.copy_style_from_selected)

        eligible_paste_targets = [
            (k, u)
            for k, u in keys
            if k in ("measurement", "annotation") and not self._session.is_locked(k, u)
        ]
        can_paste_style = self._copied_style is not None and bool(eligible_paste_targets)
        if self._copied_style is None:
            paste_style_reason = "reason_no_copied_style"
        elif not keys:
            paste_style_reason = "reason_no_selection"
        elif not has_style_source:
            paste_style_reason = "reason_no_style_target"
        else:
            paste_style_reason = "reason_locked"
        act_paste_style = menu.addAction(f"{self._t('viewer_paste_style')}\tCtrl+Shift+V")
        self._set_enabled_with_reason(
            act_paste_style,
            can_paste_style,
            f"{self._t('viewer_paste_style')} (Ctrl+Shift+V)",
            paste_style_reason,
        )
        act_paste_style.triggered.connect(self.paste_style_to_selected)

        menu.addSeparator()
        act_group = menu.addAction(self._t("viewer_group_btn"))
        self._set_enabled_with_reason(
            act_group,
            len(keys) >= 2,
            self._t("viewer_group_btn"),
            "reason_need_two_items",
        )
        act_group.triggered.connect(self.group_selected)

        has_group = any(
            (meta := self._session.get_overlay_meta(k, u)) is not None and meta[2] is not None
            for k, u in keys
        )
        act_ungroup = menu.addAction(self._t("viewer_ungroup_btn"))
        self._set_enabled_with_reason(
            act_ungroup,
            has_group,
            self._t("viewer_ungroup_btn"),
            "reason_not_grouped",
        )
        act_ungroup.triggered.connect(self.ungroup_selected)

        all_locked = bool(keys) and all(self._session.is_locked(k, u) for k, u in keys)
        lock_key = "viewer_ctx_unlock" if all_locked else "viewer_ctx_lock"
        act_lock = menu.addAction(self._t(lock_key))
        self._set_enabled_with_reason(
            act_lock, bool(keys), self._t(lock_key), "reason_no_selection"
        )
        act_lock.triggered.connect(self.toggle_lock_selected)

        layer_menu = menu.addMenu(self._t("viewer_ctx_layer"))
        layer_menu.setToolTipsVisible(True)
        layer_menu.setEnabled(bool(keys))
        for label_key, z_action in (
            ("viewer_z_front", "front"),
            ("viewer_z_forward", "forward"),
            ("viewer_z_backward", "backward"),
            ("viewer_z_back", "back"),
        ):
            act = layer_menu.addAction(self._t(label_key))
            self._set_enabled_with_reason(
                act, bool(keys), self._t(label_key), "reason_no_selection"
            )
            act.triggered.connect(
                lambda _checked=False, a=z_action: self.change_selected_z_order(a)
            )

        act_save_stamp = menu.addAction(self._t("viewer_stamp_save_ctx"))
        act_save_stamp.setIcon(get_icon("stamp", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_save_stamp,
            bool(keys),
            self._t("viewer_stamp_save_ctx"),
            "reason_no_selection",
        )
        act_save_stamp.triggered.connect(lambda: self.create_stamp_from_selection())

        can_flatten = any(k in ("measurement", "stamp", "annotation") for k, _u in keys)
        flat_reason = "reason_no_selection" if not keys else "reason_cannot_flatten"
        act_flat = menu.addAction(self._t("viewer_flatten_item"))
        act_flat.setIcon(get_icon("flatten_item", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_flat, can_flatten, self._t("viewer_flatten_item_tip"), flat_reason
        )
        act_flat.triggered.connect(self.flatten_selected_element)

        menu.addSeparator()
        can_del = any(not self._session.is_locked(k, u) for k, u in keys)
        del_reason = "reason_locked" if keys and not can_del else "reason_no_selection"
        act_del = menu.addAction(self._t("viewer_delete_overlay"))
        act_del.setIcon(get_icon("trash", dark=dark, size=16))
        self._set_enabled_with_reason(
            act_del, can_del, self._t("viewer_delete_overlay"), del_reason
        )
        act_del.triggered.connect(self._on_delete_selected_overlay)
        return menu

    def _on_canvas_context_menu(self, global_pos: QPoint, keys: list[tuple[str, int]]) -> None:
        menu = self._build_context_menu(keys)
        menu.exec(global_pos)

    @property
    def has_copied_style(self) -> bool:
        """Return True if a visual style is currently copied in the style clipboard."""
        return self._copied_style is not None

    def copy_style_from_selected(self) -> bool:
        """Copy visual style from the first selected measurement or annotation (Ctrl+Shift+C)."""
        keys = self._active_selected_keys()
        for kind, uid in keys:
            if kind == "measurement":
                m_entry = self._session.get_measurement(uid)
                if m_entry is None:
                    continue
                ms = m_entry.spec
                has_caps = ms.kind in (
                    MeasurementKind.DISTANCE,
                    MeasurementKind.POLYLINE,
                )
                self._copied_style = _CopiedVisualStyle(
                    source_kind="measurement",
                    color=ms.color,
                    line_width=ms.line_width,
                    line_style=ms.line_style,
                    opacity=ms.opacity,
                    label_style=ms.label_style,
                    end_cap=ms.end_cap if has_caps else None,
                    line_start_cap=ms.end_cap if has_caps else None,
                    line_end_cap=ms.end_cap if has_caps else None,
                    fill_color=ms.label_style.bg_color,
                    bg_opacity=ms.label_style.bg_opacity if ms.label_style.bg_enabled else 0.0,
                    font_size=ms.label_style.font_size,
                    bold=ms.label_style.bold,
                    italic=ms.label_style.italic,
                )
                if ms.points:
                    p0 = ms.points[0]
                    self._canvas.show_hud(
                        QPointF(p0.x, p0.y), self._t("viewer_style_copied_hud")
                    )
                return True
            if kind == "annotation":
                a_entry = self._session.get_annotation(uid)
                if a_entry is None:
                    continue
                an = a_entry.spec
                is_line = an.kind in (
                    AnnotationKind.LINE,
                    AnnotationKind.ARROW,
                    AnnotationKind.POLYLINE,
                )
                start_cap, end_cap = effective_line_caps(an) if is_line else (None, None)
                self._copied_style = _CopiedVisualStyle(
                    source_kind="annotation",
                    color=an.color,
                    line_width=an.line_width,
                    line_style=an.line_style,
                    opacity=an.opacity,
                    label_style=an.label_style,
                    end_cap=end_cap,
                    line_start_cap=start_cap,
                    line_end_cap=end_cap,
                    fill_color=an.fill_color,
                    bg_opacity=an.bg_opacity,
                    font_family=an.font_family,
                    font_size=an.font_size,
                    bold=an.bold,
                    italic=an.italic,
                    underline=an.underline,
                    text_align=an.text_align,
                )
                hud_pt = (
                    QPointF(an.points[0].x, an.points[0].y)
                    if an.points
                    else QPointF(an.x, an.y)
                )
                self._canvas.show_hud(hud_pt, self._t("viewer_style_copied_hud"))
                return True
        return False

    def paste_style_to_selected(self) -> int:
        """Apply copied visual style to all selected unlocked measurements/annotations (1 Undo)."""
        st = self._copied_style
        if st is None:
            return 0
        keys = self._active_selected_keys()
        targets = [
            (k, u)
            for k, u in keys
            if k in ("measurement", "annotation") and not self._session.is_locked(k, u)
        ]
        if not targets:
            return 0

        before = self._session.capture_snapshot()
        cur_page_uid = self._current_page_uid()
        updated_count = 0
        hud_pt: QPointF | None = None

        for kind, uid in targets:
            if kind == "measurement":
                m_entry = self._session.get_measurement(uid)
                if m_entry is None:
                    continue
                ms = m_entry.spec
                merged_ls = replace(
                    st.label_style,
                    offset_x=ms.label_style.offset_x,
                    offset_y=ms.label_style.offset_y,
                    show_value=(
                        st.label_style.show_value
                        if st.source_kind == "measurement"
                        else ms.label_style.show_value
                    ),
                )
                new_cap = (
                    st.end_cap
                    if (
                        st.end_cap is not None
                        and ms.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE)
                    )
                    else ms.end_cap
                )
                updated_m = replace(
                    ms,
                    color=st.color,
                    line_width=max(0.5, min(12.0, float(st.line_width))),
                    line_style=st.line_style,
                    opacity=max(0.05, min(1.0, float(st.opacity))),
                    label_style=merged_ls,
                    end_cap=new_cap,
                )
                self._session.update_measurement(uid, updated_m)
                if m_entry.page_uid == cur_page_uid:
                    self._canvas.update_measurement_overlay(uid, updated_m)
                if hud_pt is None and updated_m.points:
                    hud_pt = QPointF(updated_m.points[0].x, updated_m.points[0].y)
                updated_count += 1
            elif kind == "annotation":
                a_entry = self._session.get_annotation(uid)
                if a_entry is None:
                    continue
                an = a_entry.spec
                merged_ls = replace(
                    st.label_style,
                    offset_x=an.label_style.offset_x,
                    offset_y=an.label_style.offset_y,
                )
                changes: dict[str, object] = {
                    "color": st.color,
                    "line_width": max(0.5, min(60.0, float(st.line_width))),
                    "line_style": st.line_style,
                    "opacity": max(0.05, min(1.0, float(st.opacity))),
                    "label_style": merged_ls,
                }
                if an.kind in (
                    AnnotationKind.LINE,
                    AnnotationKind.ARROW,
                    AnnotationKind.POLYLINE,
                ):
                    if st.line_start_cap is not None:
                        changes["line_start_cap"] = st.line_start_cap
                    if st.line_end_cap is not None:
                        changes["line_end_cap"] = st.line_end_cap
                if an.kind in (
                    AnnotationKind.TEXT,
                    AnnotationKind.CALLOUT,
                    AnnotationKind.RECT,
                    AnnotationKind.ELLIPSE,
                    AnnotationKind.POLYGON,
                    AnnotationKind.CLOUD,
                    AnnotationKind.HIGHLIGHT,
                ):
                    if st.fill_color is not None:
                        changes["fill_color"] = st.fill_color
                    if st.bg_opacity is not None and an.kind is not AnnotationKind.HIGHLIGHT:
                        changes["bg_opacity"] = max(0.0, min(1.0, float(st.bg_opacity)))
                if an.kind in (
                    AnnotationKind.TEXT,
                    AnnotationKind.TYPEWRITER,
                    AnnotationKind.CALLOUT,
                ):
                    if st.font_family is not None:
                        changes["font_family"] = st.font_family
                    if st.font_size is not None:
                        changes["font_size"] = max(6.0, min(72.0, float(st.font_size)))
                    if st.bold is not None:
                        changes["bold"] = st.bold
                    if st.italic is not None:
                        changes["italic"] = st.italic
                    if st.underline is not None:
                        changes["underline"] = st.underline
                    if st.text_align is not None:
                        changes["text_align"] = st.text_align
                updated_a = replace(an, **changes)  # type: ignore[arg-type]
                self._session.update_annotation(uid, updated_a)
                if a_entry.page_uid == cur_page_uid:
                    self._canvas.update_annotation_overlay(uid, updated_a)
                if hud_pt is None:
                    hud_pt = (
                        QPointF(updated_a.points[0].x, updated_a.points[0].y)
                        if updated_a.points
                        else QPointF(updated_a.x, updated_a.y)
                    )
                updated_count += 1

        if updated_count == 0:
            return 0

        self._push_snapshot(before, "Paste style")
        if self._editing_target is not None:
            ek, eu = self._editing_target
            if ek == "measurement" and (me := self._session.get_measurement(eu)) is not None:
                self._load_measurement_into_controls(me.spec, me.uses_default_scale)
            elif ek == "annotation" and (ae := self._session.get_annotation(eu)) is not None:
                self._load_annotation_into_controls(ae.spec)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        if hud_pt is not None:
            self._canvas.show_hud(
                hud_pt,
                self._t("viewer_style_pasted_hud").format(count=updated_count),
            )
        return updated_count

    def _on_meas_editor_changed(self, *_args: object) -> None:
        if self._syncing_controls:
            return
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        unit_data = self._meas_unit_combo.currentData()
        new_unit = _coerce_enum(unit_data, MeasureUnit, entry.spec.unit)
        ls_data = self._meas_line_style_combo.currentData()
        new_style = _coerce_enum(ls_data, LineStyle, entry.spec.line_style)
        cap_data = self._meas_end_cap_combo.currentData()
        new_cap = (
            _coerce_enum(cap_data, LineEndStyle, entry.spec.end_cap)
            if entry.spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE)
            else entry.spec.end_cap
        )
        unit_changed = new_unit is not entry.spec.unit
        raw_comment = self._meas_comment_edit.text().strip()
        updated = replace(
            entry.spec,
            unit=new_unit,
            line_style=new_style,
            end_cap=new_cap,
            opacity=self._meas_opacity_spin.value() / 100.0,
            comment=raw_comment if raw_comment else None,
            line_width=float(self._meas_width_spin.value()),
        )
        self._session.update_measurement(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, updated)
        if updated.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE):
            self._syncing_controls = True
            try:
                self._meas_ref_spin.setSuffix(f" {new_unit.value}")
                self._meas_exact_length_spin.setSuffix(f" {new_unit.value}")
                if unit_changed:
                    val = evaluate_measurement(updated)
                    self._meas_ref_spin.setValue(max(0.001, val.value_in_unit))
                    self._meas_exact_length_spin.setValue(max(0.001, val.value_in_unit))
            finally:
                self._syncing_controls = False
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_meas_label_style_changed(self, style_obj: object) -> None:
        if self._syncing_controls or not isinstance(style_obj, LabelStyle):
            return
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        merged = replace(
            style_obj,
            offset_x=entry.spec.label_style.offset_x,
            offset_y=entry.spec.label_style.offset_y,
        )
        updated = replace(entry.spec, label_style=merged)
        self._session.update_measurement(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, updated)
        self._update_save_button_label()

    def _on_reset_meas_label_position(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        ls = entry.spec.label_style
        if abs(ls.offset_x) < 1e-6 and abs(ls.offset_y) < 1e-6:
            return
        before = self._session.capture_snapshot()
        updated = replace(entry.spec, label_style=replace(ls, offset_x=0.0, offset_y=0.0))
        self._session.update_measurement(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, updated)
        self._push_snapshot(before, "Reset label position")
        self._meas_label_style_group.load_style(updated.label_style, line_color=updated.color)
        self._update_save_button_label()

    def _on_annot_editor_changed(self, *_args: object) -> None:
        if self._syncing_controls:
            return
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        uid = self._editing_target[1]
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        is_text = entry.spec.kind in (
            AnnotationKind.TEXT,
            AnnotationKind.TYPEWRITER,
            AnnotationKind.CALLOUT,
        )
        is_line = entry.spec.kind in (
            AnnotationKind.ARROW,
            AnnotationKind.LINE,
            AnnotationKind.POLYLINE,
        )
        fam = self._annot_font_family_combo.currentData()
        fam_str = str(fam) if fam else "Arial"
        font_sz = float(self._annot_font_spin.value())
        is_bold = self._annot_bold_btn.isChecked()
        is_italic = self._annot_italic_btn.isChecked()
        is_under = self._annot_underline_btn.isChecked()
        align_data = self._annot_align_combo.currentData()
        align = _coerce_enum(align_data, TextAlign, entry.spec.text_align)
        ls_data = self._annot_line_style_combo.currentData()
        lstyle = _coerce_enum(ls_data, LineStyle, entry.spec.line_style)

        rich_html = entry.spec.rich_html
        plain_text = self._annot_text_edit.text()
        if is_text:
            # Partial rich-text formatting if user selected a substring in preview or Properties
            sel_fmt = QTextCharFormat()
            sel_fmt.setFontFamilies([fam_str])
            sel_fmt.setFontPointSize(font_sz)
            sel_fmt.setFontWeight(700 if is_bold else 400)
            sel_fmt.setFontItalic(is_italic)
            sel_fmt.setFontUnderline(is_under)
            inline_res = self._canvas.apply_inline_char_format(sel_fmt)
            if inline_res is not None:
                _u, plain_text, rich_html = inline_res
            elif self._annot_text_edit.textCursor().hasSelection():
                cur = self._annot_text_edit.textCursor()
                cur.mergeCharFormat(sel_fmt)
                self._annot_text_edit.setTextCursor(cur)
                plain_text = self._annot_text_edit.toPlainText()
                rich_html = self._annot_text_edit.toHtml()

        eff_start, eff_end = effective_line_caps(entry.spec)
        new_start_cap = (
            _coerce_enum(self._annot_start_cap_combo.currentData(), LineEndStyle, eff_start)
            if is_line
            else entry.spec.line_start_cap
        )
        new_end_cap: LineEndStyle | None = (
            _coerce_enum(self._annot_end_cap_combo.currentData(), LineEndStyle, eff_end)
            if is_line
            else entry.spec.line_end_cap
        )

        updated = replace(
            entry.spec,
            text=plain_text,
            rich_html=rich_html,
            font_family=fam_str,
            font_size=font_sz,
            bold=is_bold,
            italic=is_italic,
            underline=is_under,
            text_align=align,
            line_style=lstyle,
            line_start_cap=new_start_cap,
            line_end_cap=new_end_cap,
            rotation=float(self._annot_rot_spin.value()),
            width=max(4.0, float(self._annot_w_spin.value())),
            height=max(4.0, float(self._annot_h_spin.value())),
            bg_opacity=self._annot_bg_opacity_spin.value() / 100.0,
            line_width=float(self._annot_line_width_spin.value()),
            opacity=self._annot_opacity_spin.value() / 100.0,
        )
        self._session.update_annotation(uid, updated)
        if updated.kind is AnnotationKind.HIGHLIGHT:
            self._canvas.set_highlight_defaults(
                width=updated.line_width,
                opacity=updated.opacity,
            )
        else:
            self._canvas.update_tool_style_from_spec(updated)
            self._persist_tool_styles()
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_annotation_overlay(uid, updated)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def _on_annot_label_style_changed(self, style_obj: object) -> None:
        if self._syncing_controls or not isinstance(style_obj, LabelStyle):
            return
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        uid = self._editing_target[1]
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        merged = replace(
            style_obj,
            offset_x=entry.spec.label_style.offset_x,
            offset_y=entry.spec.label_style.offset_y,
        )
        updated = replace(entry.spec, label_style=merged)
        self._session.update_annotation(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_annotation_overlay(uid, updated)
        self._update_save_button_label()

    def _on_reset_annot_label_position(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "annotation":
            return
        uid = self._editing_target[1]
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        ls = entry.spec.label_style
        if abs(ls.offset_x) < 1e-6 and abs(ls.offset_y) < 1e-6:
            return
        before = self._session.capture_snapshot()
        updated = replace(entry.spec, label_style=replace(ls, offset_x=0.0, offset_y=0.0))
        self._session.update_annotation(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_annotation_overlay(uid, updated)
        self._push_snapshot(before, "Reset label position")
        self._annot_label_style_group.load_style(updated.label_style, line_color=updated.color)
        self._update_save_button_label()

    def _on_redact_editor_changed(self, *_args: object) -> None:
        if self._syncing_controls:
            return
        if self._editing_target is None or self._editing_target[0] != "redaction":
            return
        uid = self._editing_target[1]
        entry = self._session.get_redaction(uid)
        if entry is None:
            return
        raw = self._redact_overlay_edit.text().strip()
        updated = replace(entry.spec, overlay_text=raw if raw else None)
        self._session.update_redaction(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_redaction_overlay(uid, updated)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def _on_apply_ref_length_scale(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "measurement":
            return
        uid = self._editing_target[1]
        entry = self._session.get_measurement(uid)
        if entry is None or entry.spec.kind not in (
            MeasurementKind.DISTANCE,
            MeasurementKind.POLYLINE,
        ):
            return
        length = float(self._meas_ref_spin.value())
        unit = entry.spec.unit
        pts = entry.spec.points
        try:
            if entry.spec.kind is MeasurementKind.DISTANCE:
                cal = ScaleCalibration.from_reference_segment(pts[0], pts[1], length, unit)
            else:
                total_pts = sum(
                    math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y)
                    for i in range(len(pts) - 1)
                )
                cal = ScaleCalibration.from_reference_segment(
                    Point2D(0.0, 0.0), Point2D(total_pts, 0.0), length, unit
                )
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self.set_default_file_scale(cal, update_existing=True)

    def _on_stamp_kind_changed(self, _index: int) -> None:
        self._update_stamp_kind_ui()
        self._on_stamp_control_changed()

    def _on_pick_stamp_color(self) -> None:
        if self._editing_target is None or self._editing_target[0] != "stamp":
            return
        uid = self._editing_target[1]
        entry = self._session.get_stamp(uid)
        if entry is None:
            return
        cur = entry.spec.color
        if cur is None and entry.spec.preset is not None:
            cur = get_preset_stamp_color(entry.spec.preset)
        if cur is None:
            cur = (0.10, 0.25, 0.55)
        chosen = QColorDialog.getColor(QColor.fromRgbF(*cur), self, self._t("viewer_choose_color"))
        if not chosen.isValid():
            return
        rgb = (chosen.redF(), chosen.greenF(), chosen.blueF())
        updated = replace(entry.spec, color=rgb)
        self._session.update_stamp(uid, updated)
        self._style_color_button(self._stamp_color_btn, rgb)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_stamp_overlay(uid, updated)
        self._update_save_button_label()

    def _on_pick_stamp_effect_color(self, slot: str) -> None:
        cur = (
            self._stamp_recolor_rgb
            if slot == "recolor"
            else (
                self._stamp_replace_from_rgb
                if slot == "from"
                else self._stamp_replace_to_rgb
            )
        )
        chosen = QColorDialog.getColor(QColor.fromRgbF(*cur), self, self._t("viewer_choose_color"))
        if not chosen.isValid():
            return
        rgb = (chosen.redF(), chosen.greenF(), chosen.blueF())
        if slot == "recolor":
            self._stamp_recolor_rgb = rgb
            self._style_color_button(self._stamp_recolor_btn, rgb)
            self._stamp_recolor_cb.setChecked(True)
        elif slot == "from":
            self._stamp_replace_from_rgb = rgb
            self._style_color_button(self._stamp_replace_from_btn, rgb)
            self._stamp_replace_cb.setChecked(True)
        else:
            self._stamp_replace_to_rgb = rgb
            self._style_color_button(self._stamp_replace_to_btn, rgb)
            self._stamp_replace_cb.setChecked(True)
        self._on_stamp_control_changed()

    def _on_stamp_control_changed(self, *_args: object) -> None:
        if self._syncing_controls:
            return
        if self._editing_target is None or self._editing_target[0] != "stamp":
            return
        uid = self._editing_target[1]
        entry = self._session.get_stamp(uid)
        if entry is None:
            return

        kind_data = self._stamp_kind_combo.currentData()
        kind = kind_data if isinstance(kind_data, StampKind) else StampKind(kind_data)
        new_placement = replace(
            entry.spec.placement,
            width=float(self._stamp_width_spin.value()),
            height=float(self._stamp_height_spin.value()),
            rotation=float(self._stamp_rot_spin.value()),
            opacity=self._stamp_opacity_spin.value() / 100.0,
        )
        recolor = self._stamp_recolor_rgb if self._stamp_recolor_cb.isChecked() else None
        rep_from = (
            self._stamp_replace_from_rgb if self._stamp_replace_cb.isChecked() else None
        )
        rep_to = self._stamp_replace_to_rgb if self._stamp_replace_cb.isChecked() else None
        rep_tol = self._stamp_replace_tol_spin.value() / 100.0

        if kind is StampKind.PRESET:
            pd = self._stamp_preset_combo.currentData()
            preset = pd if isinstance(pd, StampPreset) else StampPreset(pd)
            updated = StampSpec(
                kind=StampKind.PRESET,
                placement=new_placement,
                preset=preset,
                lang=self._lang,
                include_date=self._stamp_date_cb.isChecked(),
                date_str=entry.spec.date_str,
                signer=self._stamp_signer_edit.text().strip() or None,
                as_annotation=self._stamp_as_annot_cb.isChecked(),
                color=entry.spec.color,
                recolor=recolor,
                replace_from_color=rep_from,
                replace_to_color=rep_to,
                replace_tolerance=rep_tol,
            )
        elif kind is StampKind.TEXT:
            text = self._stamp_text_edit.text().strip()
            if not text:
                return
            updated = StampSpec(
                kind=StampKind.TEXT,
                placement=new_placement,
                text=text,
                lang=self._lang,
                include_date=self._stamp_date_cb.isChecked(),
                date_str=entry.spec.date_str,
                signer=self._stamp_signer_edit.text().strip() or None,
                as_annotation=self._stamp_as_annot_cb.isChecked(),
                color=entry.spec.color,
                recolor=recolor,
                replace_from_color=rep_from,
                replace_to_color=rep_to,
                replace_tolerance=rep_tol,
            )
        else:
            img_text = self._stamp_image_edit.text().strip()
            if not img_text:
                return
            updated = StampSpec(
                kind=StampKind.IMAGE,
                placement=new_placement,
                image_path=Path(img_text),
                lang=self._lang,
                as_annotation=self._stamp_as_annot_cb.isChecked(),
                color=entry.spec.color,
                recolor=recolor,
                replace_from_color=rep_from,
                replace_to_color=rep_to,
                replace_tolerance=rep_tol,
            )

        self._session.update_stamp(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_stamp_overlay(uid, updated)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_browse_stamp_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self._t("dialog_open_images"), "", self._t("filter_stamp_images")
        )
        if path:
            self._stamp_image_edit.setText(path)
            self._on_stamp_control_changed()

    def _build_stamp_spec(self, pt: Point2D) -> StampSpec | None:
        raw_kind = self._stamp_kind_combo.currentData()
        if isinstance(raw_kind, StampKind):
            kind = raw_kind
        elif isinstance(raw_kind, str):
            kind = StampKind(raw_kind)
        else:
            return None

        width = self._stamp_width_spin.value()
        height = self._stamp_height_spin.value()
        placement = StampPlacement(
            page_number=self._current_page_index + 1,
            x=pt.x - width / 2.0,
            y=pt.y - height / 2.0,
            width=width,
            height=height,
            rotation=self._stamp_rot_spin.value(),
            opacity=self._stamp_opacity_spin.value() / 100.0,
        )

        if kind is StampKind.PRESET:
            preset = self._stamp_preset_combo.currentData()
            pv = preset if isinstance(preset, StampPreset) else StampPreset(preset)
            return StampSpec(
                kind=StampKind.PRESET,
                placement=placement,
                preset=pv,
                lang=self._lang,
                include_date=self._stamp_date_cb.isChecked(),
                signer=self._stamp_signer_edit.text().strip() or None,
                as_annotation=self._stamp_as_annot_cb.isChecked(),
            )
        if kind is StampKind.TEXT:
            text = self._stamp_text_edit.text().strip()
            if not text:
                self._emit_error(self._t("viewer_err_empty_stamp_text"))
                return None
            return StampSpec(
                kind=StampKind.TEXT,
                placement=placement,
                text=text,
                lang=self._lang,
                include_date=self._stamp_date_cb.isChecked(),
                signer=self._stamp_signer_edit.text().strip() or None,
                as_annotation=self._stamp_as_annot_cb.isChecked(),
            )

        img_text = self._stamp_image_edit.text().strip()
        if not img_text:
            self._emit_error(self._t("viewer_err_missing_stamp_image"))
            return None
        return StampSpec(
            kind=StampKind.IMAGE,
            placement=placement,
            image_path=Path(img_text),
            lang=self._lang,
            as_annotation=self._stamp_as_annot_cb.isChecked(),
        )

    def _on_stamp_place_requested(self, pt: Point2D) -> None:
        if self._session.page_count == 0:
            return
        try:
            spec = self._build_stamp_spec(pt)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        if spec is not None:
            uid = self.add_stamp(spec)
            self.set_mode(ViewerMode.SELECT)
            self._canvas.select_overlay("stamp", uid)

    def _on_canvas_annotation_created(self, spec: object) -> None:
        if not isinstance(spec, AnnotationSpec):
            return
        uid = self.add_annotation(spec)
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlay("annotation", uid)

    def _on_canvas_redaction_created(self, spec: object) -> None:
        if not isinstance(spec, RedactionBox):
            return
        uid = self.add_redaction(spec)
        self.set_mode(ViewerMode.SELECT)
        self._canvas.select_overlay("redaction", uid)

    def _propagate_group_translation(
        self, moved_kind: str, moved_uid: int, dx: float, dy: float
    ) -> None:
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return
        meta = self._session.get_overlay_meta(moved_kind, moved_uid)
        if meta is None or meta[2] is None:
            return
        gid = meta[2]
        cur_page_uid = self._current_page_uid()
        for kind, uid in self._session.group_members(gid):
            if (kind, uid) == (moved_kind, moved_uid) or self._session.is_locked(kind, uid):
                continue
            if kind == "stamp":
                s_entry = self._session.get_stamp(uid)
                if s_entry is None:
                    continue
                pl = s_entry.spec.placement
                new_spec = replace(s_entry.spec, placement=replace(pl, x=pl.x + dx, y=pl.y + dy))
                self._session.update_stamp(uid, new_spec)
                if s_entry.page_uid == cur_page_uid:
                    self._canvas.update_stamp_overlay(uid, new_spec)
            elif kind == "measurement":
                m_entry = self._session.get_measurement(uid)
                if m_entry is None:
                    continue
                new_pts = tuple(Point2D(p.x + dx, p.y + dy) for p in m_entry.spec.points)
                new_mspec = replace(m_entry.spec, points=new_pts)
                self._session.update_measurement(uid, new_mspec)
                if m_entry.page_uid == cur_page_uid:
                    self._canvas.update_measurement_overlay(uid, new_mspec)
            elif kind == "annotation":
                a_entry = self._session.get_annotation(uid)
                if a_entry is None:
                    continue
                a0 = a_entry.spec
                if a0.kind is AnnotationKind.ARROW and len(a0.points) == 2:
                    new_apts = tuple(Point2D(p.x + dx, p.y + dy) for p in a0.points)
                    new_aspec = replace(a0, points=new_apts)
                else:
                    new_anchor = (
                        Point2D(a0.anchor.x + dx, a0.anchor.y + dy)
                        if a0.anchor is not None
                        else None
                    )
                    new_aspec = replace(a0, x=a0.x + dx, y=a0.y + dy, anchor=new_anchor)
                self._session.update_annotation(uid, new_aspec)
                if a_entry.page_uid == cur_page_uid:
                    self._canvas.update_annotation_overlay(uid, new_aspec)
            elif kind == "redaction":
                r_entry = self._session.get_redaction(uid)
                if r_entry is None:
                    continue
                r0 = r_entry.spec
                new_rspec = replace(r0, x=r0.x + dx, y=r0.y + dy)
                self._session.update_redaction(uid, new_rspec)
                if r_entry.page_uid == cur_page_uid:
                    self._canvas.update_redaction_overlay(uid, new_rspec)

    def _on_canvas_measurement_changed(self, uid: int, updated_spec: object) -> None:
        if not isinstance(updated_spec, MeasurementSpec):
            return
        entry = self._session.get_measurement(uid)
        if entry is None:
            return
        before = self._session.capture_snapshot()
        old_pts = entry.spec.points
        new_pts = updated_spec.points
        dx = dy = 0.0
        if len(old_pts) == len(new_pts) and old_pts:
            deltas_x = [np.x - op.x for op, np in zip(old_pts, new_pts, strict=True)]
            deltas_y = [np.y - op.y for op, np in zip(old_pts, new_pts, strict=True)]
            if all(abs(d - deltas_x[0]) < 1e-4 for d in deltas_x) and all(
                abs(d - deltas_y[0]) < 1e-4 for d in deltas_y
            ):
                dx, dy = deltas_x[0], deltas_y[0]
        self._session.update_measurement(uid, updated_spec)
        self._propagate_group_translation("measurement", uid, dx, dy)
        self._push_snapshot(before, "Transform measurement")
        if self._editing_target == ("measurement", uid):
            self._load_measurement_into_controls(updated_spec, entry.uses_default_scale)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_canvas_stamp_changed(self, uid: int, updated_spec: object) -> None:
        if not isinstance(updated_spec, StampSpec):
            return
        entry = self._session.get_stamp(uid)
        if entry is None:
            return
        before = self._session.capture_snapshot()
        old_pl = entry.spec.placement
        new_pl = updated_spec.placement
        dx = dy = 0.0
        if (
            abs(old_pl.width - new_pl.width) < 1e-4
            and abs(old_pl.height - new_pl.height) < 1e-4
            and abs(old_pl.rotation - new_pl.rotation) < 1e-4
        ):
            dx = new_pl.x - old_pl.x
            dy = new_pl.y - old_pl.y
        self._session.update_stamp(uid, updated_spec)
        self._propagate_group_translation("stamp", uid, dx, dy)
        self._push_snapshot(before, "Transform stamp")
        if self._editing_target == ("stamp", uid):
            self._load_stamp_into_controls(updated_spec)
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_canvas_annotation_changed(self, uid: int, updated_spec: object) -> None:
        if not isinstance(updated_spec, AnnotationSpec):
            return
        entry = self._session.get_annotation(uid)
        if entry is None:
            return
        before = self._session.capture_snapshot()
        old_s = entry.spec
        dx = dy = 0.0
        if (
            len(old_s.points) >= 2
            and len(old_s.points) == len(updated_spec.points)
        ):
            deltas_x = [
                np.x - op.x for op, np in zip(old_s.points, updated_spec.points, strict=True)
            ]
            deltas_y = [
                np.y - op.y for op, np in zip(old_s.points, updated_spec.points, strict=True)
            ]
            if all(abs(d - deltas_x[0]) < 1e-4 for d in deltas_x) and all(
                abs(d - deltas_y[0]) < 1e-4 for d in deltas_y
            ):
                dx, dy = deltas_x[0], deltas_y[0]
        elif abs(old_s.width - updated_spec.width) < 1e-4 and (
            abs(old_s.height - updated_spec.height) < 1e-4
        ):
            dx = updated_spec.x - old_s.x
            dy = updated_spec.y - old_s.y
        self._session.update_annotation(uid, updated_spec)
        self._propagate_group_translation("annotation", uid, dx, dy)
        self._push_snapshot(before, "Transform annotation")
        if self._editing_target == ("annotation", uid):
            self._load_annotation_into_controls(updated_spec)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def _on_canvas_redaction_changed(self, uid: int, updated_spec: object) -> None:
        if not isinstance(updated_spec, RedactionBox):
            return
        entry = self._session.get_redaction(uid)
        if entry is None:
            return
        before = self._session.capture_snapshot()
        old_r = entry.spec
        dx = dy = 0.0
        if (
            abs(old_r.width - updated_spec.width) < 1e-4
            and abs(old_r.height - updated_spec.height) < 1e-4
        ):
            dx = updated_spec.x - old_r.x
            dy = updated_spec.y - old_r.y
        self._session.update_redaction(uid, updated_spec)
        self._propagate_group_translation("redaction", uid, dx, dy)
        self._push_snapshot(before, "Transform redaction")
        if self._editing_target == ("redaction", uid):
            self._load_redaction_into_controls(updated_spec)
        self._refresh_overlays_list()
        self._update_save_button_label()

    def _on_canvas_element_selected(self, kind: str, uid: int) -> None:
        for row in range(self._overlays_list.count()):
            item = self._overlays_list.item(row)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == (kind, uid):
                self._overlays_list.blockSignals(True)
                self._overlays_list.setCurrentRow(row)
                self._overlays_list.blockSignals(False)
                break
        if self._canvas.mode is ViewerMode.SELECT:
            self._sync_properties_target(kind, uid, open_dock=False)
        self._update_action_states()

    def _on_canvas_selection_cleared(self) -> None:
        if self._canvas.mode is ViewerMode.SELECT and self._editing_target is not None:
            self._editing_target = None
            self._update_edit_mode_ui()
        self._update_action_states()

    def _on_overlay_list_double_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, uid = data
        if isinstance(kind, str) and isinstance(uid, int):
            self.edit_element(kind, uid)

    def _on_delete_selected_overlay(self) -> None:
        keys = self._active_selected_keys()
        if not keys:
            return
        unlocked = [(k, u) for k, u in keys if not self._session.is_locked(k, u)]
        if not unlocked:
            return
        before = self._session.capture_snapshot()
        removed_any = False
        for kind, uid in unlocked:
            removed = False
            if kind == "measurement":
                removed = self._session.remove_measurement(uid)
            elif kind == "stamp":
                removed = self._session.remove_stamp(uid)
            elif kind == "annotation":
                removed = self._session.remove_annotation(uid)
            elif kind == "redaction":
                removed = self._session.remove_redaction(uid)
            if removed:
                removed_any = True
                self._canvas.remove_overlay(kind, uid)
                if self._editing_target == (kind, uid):
                    self._editing_target = None
        if removed_any:
            self._push_snapshot(before, "Delete overlays")
            self._update_edit_mode_ui()
            self._refresh_overlays_list()
            self._update_save_button_label()
            self._refresh_doc_info()

    def _current_page_uid(self) -> int | None:
        if self._session.page_count == 0:
            return None
        return self._session.page_uid_at(self._current_page_index)

    # ------------------------------------------------------------------
    # Thumbnail quick-edit actions (in-memory, undoable)
    # ------------------------------------------------------------------

    def _on_thumb_rotate(self, page_num: int, angle: int) -> None:
        idx = page_num - 1
        if idx < 0 or idx >= self._session.page_count:
            return
        before = self._session.capture_snapshot()
        self._session.rotate_page(idx, angle)
        self._push_snapshot(before, "Rotate page")
        self._refresh_thumbnails()
        if idx == self._current_page_index:
            self._load_current_page()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_thumb_move(self, page_num: int, delta: int) -> None:
        idx = page_num - 1
        if idx < 0 or idx >= self._session.page_count:
            return
        before = self._session.capture_snapshot()
        new_idx = self._session.move_page(idx, delta)
        if new_idx == idx:
            return
        self._current_page_index = new_idx
        self._push_snapshot(before, "Move page")
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_doc_controls()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_thumb_delete(self, page_num: int) -> None:
        idx = page_num - 1
        if idx < 0 or idx >= self._session.page_count or self._session.page_count <= 1:
            return
        before = self._session.capture_snapshot()
        try:
            new_idx = self._session.delete_page(idx)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self._current_page_index = new_idx
        self._editing_target = None
        self._push_snapshot(before, "Delete page")
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    # ------------------------------------------------------------------
    # Background worker bridge & cleanup
    # ------------------------------------------------------------------

    def _start_worker(self, task: Callable[[], OperationResult]) -> None:
        if self._active_worker is not None:
            return
        worker = CoreTaskWorker(task)
        self._active_worker = worker
        worker.signals.finished.connect(
            self._on_worker_finished, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.failed.connect(self._on_worker_failed, Qt.ConnectionType.QueuedConnection)
        self._thread_pool.start(worker)

    def _on_worker_finished(self, result: object) -> None:
        self._active_worker = None
        if isinstance(result, OperationResult):
            if result.operation == "session_save_copy" and result.status.value == "success":
                self._session._is_dirty = False
                self._update_save_button_label()
                self._refresh_doc_info()
            if self._on_result is not None:
                self._on_result(result)

    def _on_worker_failed(self, error_message: str) -> None:
        self._active_worker = None
        self._emit_error(error_message)

    def _emit_error(self, message: str) -> None:
        if self._on_error is not None:
            self._on_error(message)
        else:
            QMessageBox.warning(self, self._t("error_title"), message)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._canvas.finish_inline_text_edit()
            if self._canvas.cancel_active_interactions():
                event.accept()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self.close_all_documents()
        self._canvas.shutdown_renderer()
        super().closeEvent(event)
