"""Interactive A1/A0 PDF Viewer & Editor tab with in-memory session and live properties."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QCloseEvent, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core import (
    InvalidInputError,
    MeasurementKind,
    MeasurementSpec,
    MeasureUnit,
    OperationResult,
    Point2D,
    ScaleCalibration,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    evaluate_measurement,
    get_preset_stamp_text,
)
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.viewer.canvas import PdfCanvasView, ViewerMode, extract_dropped_pdf
from pedro_editor.ui.viewer.document_session import DocumentSession
from pedro_editor.ui.viewer.thumbnails import ThumbnailSidebar
from pedro_editor.ui.viewer.tile_cache import PdfTileCache
from pedro_editor.ui.worker import CoreTaskWorker

_SCALE_PRESETS: tuple[float, ...] = (1.0, 20.0, 50.0, 100.0, 200.0, 500.0)


def _stamp_display_label(spec: StampSpec, lang: str) -> str:
    if spec.kind is StampKind.PRESET and spec.preset is not None:
        return get_preset_stamp_text(spec.preset, lang)
    if spec.kind is StampKind.TEXT and spec.text is not None:
        return spec.text.strip()
    if spec.kind is StampKind.IMAGE and spec.image_path is not None:
        return spec.image_path.name
    return "Stamp"


class PdfViewerTab(QWidget):
    """Tab widget combining tiled PDF viewer, thumbnail sidebar, and collapsible properties."""

    def __init__(
        self,
        lang: str = DEFAULT_LANGUAGE,
        *,
        on_result: Callable[[OperationResult], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._on_result = on_result
        self._on_error = on_error
        self._thread_pool = QThreadPool.globalInstance()
        self._active_worker: CoreTaskWorker | None = None

        self._session = DocumentSession()
        self._current_page_index: int = 0
        self._tile_cache = PdfTileCache()

        self._editing_target: tuple[str, int] | None = None
        self._syncing_controls: bool = False
        self._syncing_docks: bool = False

        self.setAcceptDrops(True)
        self._build_ui()
        self._connect_signals()
        self.retranslate_ui(self._lang)
        self._update_doc_controls()
        self._update_stamp_kind_ui()
        self._update_edit_mode_ui()

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Row 1: file / page nav / zoom / panel toggles
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self._open_btn = QPushButton()
        self._save_btn = QPushButton()
        self._flatten_save_cb = QCheckBox()
        top_bar.addWidget(self._open_btn)
        top_bar.addWidget(self._save_btn)
        top_bar.addWidget(self._flatten_save_cb)

        top_bar.addSpacing(10)
        self._prev_btn = QPushButton("<")
        self._prev_btn.setFixedWidth(30)
        self._page_spin = QSpinBox()
        self._page_spin.setMinimum(1)
        self._page_spin.setMaximum(1)
        self._page_spin.setFixedWidth(64)
        self._page_total_label = QLabel("/ 0")
        self._next_btn = QPushButton(">")
        self._next_btn.setFixedWidth(30)
        top_bar.addWidget(self._prev_btn)
        top_bar.addWidget(self._page_spin)
        top_bar.addWidget(self._page_total_label)
        top_bar.addWidget(self._next_btn)

        top_bar.addStretch(1)
        self._zoom_out_btn = QPushButton("-")
        self._zoom_out_btn.setFixedWidth(30)
        self._zoom_label = QLabel("100%")
        self._zoom_label.setMinimumWidth(48)
        self._zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._zoom_in_btn = QPushButton("+")
        self._zoom_in_btn.setFixedWidth(30)
        self._fit_width_btn = QPushButton()
        self._fit_page_btn = QPushButton()
        top_bar.addWidget(self._zoom_out_btn)
        top_bar.addWidget(self._zoom_label)
        top_bar.addWidget(self._zoom_in_btn)
        top_bar.addWidget(self._fit_width_btn)
        top_bar.addWidget(self._fit_page_btn)

        top_bar.addSpacing(8)
        self._toggle_thumbs_btn = QToolButton()
        self._toggle_thumbs_btn.setCheckable(True)
        self._toggle_thumbs_btn.setChecked(True)
        self._toggle_thumbs_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._toggle_props_btn = QToolButton()
        self._toggle_props_btn.setCheckable(True)
        self._toggle_props_btn.setChecked(False)
        self._toggle_props_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        top_bar.addWidget(self._toggle_thumbs_btn)
        top_bar.addWidget(self._toggle_props_btn)
        root.addLayout(top_bar)

        # Row 2: tool mode toolbar
        tool_bar = QHBoxLayout()
        tool_bar.setSpacing(4)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_buttons: dict[ViewerMode, QToolButton] = {}
        for mode in (
            ViewerMode.SELECT,
            ViewerMode.PAN,
            ViewerMode.CALIBRATE,
            ViewerMode.DISTANCE,
            ViewerMode.POLYLINE,
            ViewerMode.AREA,
            ViewerMode.STAMP,
        ):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            self._mode_group.addButton(btn)
            self._mode_buttons[mode] = btn
            tool_bar.addWidget(btn)
        self._mode_buttons[ViewerMode.SELECT].setChecked(True)
        tool_bar.addStretch(1)
        self._doc_info_label = QLabel()
        tool_bar.addWidget(self._doc_info_label)
        root.addLayout(tool_bar)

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

        self._thumbnails = ThumbnailSidebar(self._lang, show_header=False)
        self._thumbs_dock = QDockWidget(self._workspace)
        self._thumbs_dock.setObjectName("thumbs_dock")
        self._thumbs_dock.setAllowedAreas(dock_areas)
        self._thumbs_dock.setFeatures(dock_features)
        self._thumbs_dock.setWidget(self._thumbnails)

        self._properties_panel = self._build_properties_panel()
        self._props_dock = QDockWidget(self._workspace)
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
            [self._thumbs_dock, self._props_dock], [185, 290], Qt.Orientation.Horizontal
        )

        self._props_dock.setVisible(False)
        self._properties_panel.setVisible(False)
        root.addWidget(self._workspace, stretch=1)

    def _build_properties_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(0)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(4)

        # Inner header kept hidden (QDockWidget provides the draggable title bar)
        # while _props_close_btn remains wired for programmatic/test close actions.
        self._props_header = QWidget()
        header = QHBoxLayout(self._props_header)
        header.setContentsMargins(6, 4, 4, 0)
        header.setSpacing(4)
        self._props_title_label = QLabel()
        title_font = self._props_title_label.font()
        title_font.setBold(True)
        self._props_title_label.setFont(title_font)
        header.addWidget(self._props_title_label, stretch=1)

        self._props_close_btn = QToolButton()
        self._props_close_btn.setText("×")
        self._props_close_btn.setAutoRaise(True)
        self._props_close_btn.setFixedSize(22, 22)
        header.addWidget(self._props_close_btn)
        self._props_header.setVisible(False)
        panel_layout.addWidget(self._props_header)

        # Context banner when editing an existing overlay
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
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumWidth(0)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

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
        layout.addWidget(self._scale_group)

        # Measurement editor (visible when editing a measurement)
        self._meas_edit_group = QGroupBox()
        meas_form = QFormLayout(self._meas_edit_group)

        self._meas_unit_lbl = QLabel()
        self._meas_unit_combo = QComboBox()
        self._meas_unit_combo.addItem("m", MeasureUnit.M)
        self._meas_unit_combo.addItem("cm", MeasureUnit.CM)
        self._meas_unit_combo.addItem("mm", MeasureUnit.MM)
        meas_form.addRow(self._meas_unit_lbl, self._meas_unit_combo)

        self._meas_label_lbl = QLabel()
        self._meas_label_edit = QLineEdit()
        meas_form.addRow(self._meas_label_lbl, self._meas_label_edit)

        self._meas_width_lbl = QLabel()
        self._meas_width_spin = QDoubleSpinBox()
        self._meas_width_spin.setRange(0.5, 12.0)
        self._meas_width_spin.setSingleStep(0.5)
        self._meas_width_spin.setValue(1.5)
        self._meas_width_spin.setSuffix(" pt")
        meas_form.addRow(self._meas_width_lbl, self._meas_width_spin)

        self._meas_ref_lbl = QLabel()
        self._meas_ref_spin = QDoubleSpinBox()
        self._meas_ref_spin.setRange(0.001, 1_000_000.0)
        self._meas_ref_spin.setDecimals(3)
        self._meas_ref_spin.setValue(1.0)
        meas_form.addRow(self._meas_ref_lbl, self._meas_ref_spin)

        self._meas_apply_scale_btn = QPushButton()
        meas_form.addRow(self._meas_apply_scale_btn)
        self._meas_edit_group.setVisible(False)
        layout.addWidget(self._meas_edit_group)

        # Stamp builder / live editor
        self._stamp_group = QGroupBox()
        stamp_form = QFormLayout(self._stamp_group)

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

        self._stamp_date_cb = QCheckBox()
        self._stamp_date_cb.setChecked(True)
        stamp_form.addRow("", self._stamp_date_cb)

        self._stamp_signer_lbl = QLabel()
        self._stamp_signer_edit = QLineEdit()
        stamp_form.addRow(self._stamp_signer_lbl, self._stamp_signer_edit)

        size_row = QWidget()
        size_layout = QHBoxLayout(size_row)
        size_layout.setContentsMargins(0, 0, 0, 0)
        self._stamp_width_spin = QDoubleSpinBox()
        self._stamp_width_spin.setRange(16.0, 1200.0)
        self._stamp_width_spin.setValue(180.0)
        self._stamp_width_spin.setSuffix(" pt")
        self._stamp_height_spin = QDoubleSpinBox()
        self._stamp_height_spin.setRange(12.0, 800.0)
        self._stamp_height_spin.setValue(72.0)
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
        stamp_form.addRow("", self._stamp_as_annot_cb)
        layout.addWidget(self._stamp_group)

        # Overlays list
        self._overlays_group = QGroupBox()
        ov_layout = QVBoxLayout(self._overlays_group)
        self._overlays_list = QListWidget()
        self._overlays_list.setMinimumHeight(100)
        ov_layout.addWidget(self._overlays_list)
        ov_btns = QHBoxLayout()
        self._delete_overlay_btn = QPushButton()
        self._clear_overlays_btn = QPushButton()
        ov_btns.addWidget(self._delete_overlay_btn)
        ov_btns.addWidget(self._clear_overlays_btn)
        ov_layout.addLayout(ov_btns)
        layout.addWidget(self._overlays_group)

        layout.addStretch(1)
        scroll.setWidget(container)
        panel_layout.addWidget(scroll, stretch=1)
        return panel

    def _connect_signals(self) -> None:
        self._open_btn.clicked.connect(self._on_open_clicked)
        self._save_btn.clicked.connect(self._on_save_clicked)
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
        self._thumbs_dock.toggleViewAction().toggled.connect(self._on_thumbs_dock_toggled)
        self._props_dock.toggleViewAction().toggled.connect(self._on_props_dock_toggled)
        self._thumbs_dock.dockLocationChanged.connect(self._on_thumbs_dock_location_changed)
        self._thumbnails.close_requested.connect(lambda: self.set_thumbnails_visible(False))
        self._props_close_btn.clicked.connect(lambda: self.set_properties_visible(False))
        self._done_edit_btn.clicked.connect(self._exit_edit_mode)

        for mode, btn in self._mode_buttons.items():
            btn.clicked.connect(lambda checked, m=mode: self.set_mode(m) if checked else None)

        self._thumbnails.page_selected.connect(self.go_to_page)
        self._thumbnails.rotate_requested.connect(self._on_thumb_rotate)
        self._thumbnails.move_requested.connect(self._on_thumb_move)
        self._thumbnails.delete_requested.connect(self._on_thumb_delete)

        self._scale_combo.currentIndexChanged.connect(self._on_scale_preset_changed)
        self._unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        self._set_default_scale_btn.clicked.connect(self._on_set_default_scale_clicked)

        # Measurement live editor signals
        self._meas_unit_combo.currentIndexChanged.connect(self._on_meas_editor_changed)
        self._meas_label_edit.textEdited.connect(self._on_meas_editor_changed)
        self._meas_width_spin.valueChanged.connect(self._on_meas_editor_changed)
        self._meas_apply_scale_btn.clicked.connect(self._on_apply_ref_length_scale)

        # Stamp creation & live editor signals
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

        # Overlays list signals
        self._delete_overlay_btn.clicked.connect(self._on_delete_selected_overlay)
        self._clear_overlays_btn.clicked.connect(self.clear_overlays)
        self._overlays_list.itemDoubleClicked.connect(self._on_overlay_list_double_clicked)

        # Canvas signals
        self._canvas.calibration_segment_picked.connect(self._on_calibration_segment_picked)
        self._canvas.measurement_created.connect(self.add_measurement)
        self._canvas.measurement_changed.connect(self._on_canvas_measurement_changed)
        self._canvas.stamp_place_requested.connect(self._on_stamp_place_requested)
        self._canvas.stamp_changed.connect(self._on_canvas_stamp_changed)
        self._canvas.element_edit_requested.connect(self.edit_element)
        self._canvas.element_selected.connect(self._on_canvas_element_selected)
        self._canvas.delete_selected_requested.connect(self._on_delete_selected_overlay)
        self._canvas.pdf_file_dropped.connect(self._on_pdf_dropped)

    # ------------------------------------------------------------------
    # i18n
    # ------------------------------------------------------------------

    def retranslate_ui(self, lang: str) -> None:
        """Retranslate all viewer labels, buttons, and preset combos to ``lang``."""
        self._lang = lang if lang in ("pl", "en") else "en"
        self._update_save_button_label()
        self._open_btn.setText(self._t("viewer_open_pdf"))
        self._flatten_save_cb.setText(self._t("viewer_flatten_on_save"))
        self._fit_width_btn.setText(self._t("viewer_fit_width"))
        self._fit_page_btn.setText(self._t("viewer_fit_page"))
        self._toggle_thumbs_btn.setText(self._t("viewer_toggle_thumbs"))
        self._toggle_props_btn.setText(self._t("viewer_toggle_props"))
        self._props_close_btn.setToolTip(self._t("viewer_close_panel"))
        self._done_edit_btn.setText(self._t("viewer_props_done_edit"))

        mode_keys = {
            ViewerMode.SELECT: "viewer_mode_select",
            ViewerMode.PAN: "viewer_mode_pan",
            ViewerMode.CALIBRATE: "viewer_mode_calibrate",
            ViewerMode.DISTANCE: "viewer_mode_distance",
            ViewerMode.POLYLINE: "viewer_mode_polyline",
            ViewerMode.AREA: "viewer_mode_area",
            ViewerMode.STAMP: "viewer_mode_stamp",
        }
        for mode, btn in self._mode_buttons.items():
            btn.setText(self._t(mode_keys[mode]))

        self._thumbnails.retranslate_ui(self._lang)
        self._thumbs_dock.setWindowTitle(self._t("viewer_pages_title"))

        self._scale_group.setTitle(self._t("viewer_scale_group"))
        self._scale_preset_lbl.setText(self._t("viewer_scale_preset"))
        self._active_scale_lbl.setText(self._t("viewer_scale_active"))
        self._unit_lbl.setText(self._t("viewer_unit"))
        self._set_default_scale_btn.setText(self._t("viewer_scale_set_default"))

        custom_idx = self._scale_combo.count() - 1
        if custom_idx >= 0 and self._scale_combo.itemData(custom_idx) is None:
            self._scale_combo.setItemText(custom_idx, self._t("viewer_scale_custom"))

        self._meas_edit_group.setTitle(self._t("viewer_meas_group"))
        self._meas_unit_lbl.setText(self._t("viewer_unit"))
        self._meas_label_lbl.setText(self._t("viewer_meas_label_override"))
        self._meas_label_edit.setPlaceholderText(self._t("viewer_meas_label_placeholder"))
        self._meas_width_lbl.setText(self._t("viewer_meas_line_width"))
        self._meas_ref_lbl.setText(self._t("viewer_meas_ref_length"))
        self._meas_apply_scale_btn.setText(self._t("viewer_meas_apply_scale"))

        self._stamp_group.setTitle(self._t("viewer_stamp_group"))
        self._stamp_kind_lbl.setText(self._t("viewer_stamp_kind"))
        kind_labels = {
            StampKind.PRESET: "viewer_stamp_kind_preset",
            StampKind.TEXT: "viewer_stamp_kind_text",
            StampKind.IMAGE: "viewer_stamp_kind_image",
        }
        for i in range(self._stamp_kind_combo.count()):
            data = self._stamp_kind_combo.itemData(i)
            if isinstance(data, StampKind):
                kind_val = data
            elif isinstance(data, str):
                kind_val = StampKind(data)
            else:
                continue
            self._stamp_kind_combo.setItemText(i, self._t(kind_labels[kind_val]))

        self._stamp_preset_lbl.setText(self._t("viewer_stamp_preset"))
        for i in range(self._stamp_preset_combo.count()):
            preset = self._stamp_preset_combo.itemData(i)
            if isinstance(preset, StampPreset):
                preset_val = preset
            elif isinstance(preset, str):
                preset_val = StampPreset(preset)
            else:
                continue
            self._stamp_preset_combo.setItemText(
                i, get_preset_stamp_text(preset_val, self._lang)
            )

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

        self._overlays_group.setTitle(self._t("viewer_overlays_group"))
        self._delete_overlay_btn.setText(self._t("viewer_delete_overlay"))
        self._clear_overlays_btn.setText(self._t("viewer_clear_overlays"))

        self._update_edit_mode_ui()
        self._refresh_doc_info()
        self._refresh_overlays_list()

    # ------------------------------------------------------------------
    # Public API (usable by UI & headless tests)
    # ------------------------------------------------------------------

    @property
    def thumbs_dock(self) -> QDockWidget:
        """Movable/floatable dock widget hosting page thumbnails."""
        return self._thumbs_dock

    @property
    def props_dock(self) -> QDockWidget:
        """Movable/floatable dock widget hosting the properties panel."""
        return self._props_dock

    @property
    def session(self) -> DocumentSession:
        """Underlying in-memory :class:`DocumentSession`."""
        return self._session

    @property
    def document_path(self) -> Path | None:
        """Path of the currently opened PDF document, if any."""
        return self._session.path

    @property
    def page_count(self) -> int:
        """Number of logical pages in the currently opened session."""
        return self._session.page_count

    @property
    def current_page_index(self) -> int:
        """Current 0-based page index."""
        return self._current_page_index

    @property
    def calibration(self) -> ScaleCalibration:
        """Active default measurement scale calibration."""
        return self._session.default_calibration

    @property
    def unit(self) -> MeasureUnit:
        """Active measurement display unit."""
        return self._session.unit

    @property
    def measurements(self) -> tuple[MeasurementSpec, ...]:
        """Tuple of currently staged measurement specifications."""
        return tuple(item.spec for item in self._session.all_measurements())

    @property
    def stamps(self) -> tuple[StampSpec, ...]:
        """Tuple of currently staged stamp specifications."""
        return tuple(item.spec for item in self._session.all_stamps())

    def open_document(self, path: Path | str, password: str | None = None) -> int:
        """Open ``path`` into a fresh in-memory session, returning the page count."""
        target = Path(path)
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._tile_cache.clear()
        self._editing_target = None

        self._session.open(target, password=password)
        self._current_page_index = 0
        self._sync_scale_controls(self._session.default_calibration)
        self._canvas.set_calibration(self._session.default_calibration)
        self._canvas.set_unit(self._session.unit)

        self._refresh_thumbnails()
        self._load_current_page()
        self._canvas.fit_page()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_doc_info()
        self._refresh_overlays_list()
        return self._session.page_count

    def close_document(self) -> None:
        """Close the active session handle and clear caches cleanly (safe on Windows)."""
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._overlays_list.clear()
        self._tile_cache.clear()
        self._session.close()
        self._current_page_index = 0
        self._editing_target = None
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_doc_info()

    def _on_thumbs_dock_location_changed(self, area: Qt.DockWidgetArea) -> None:
        horizontal = area in (
            Qt.DockWidgetArea.TopDockWidgetArea,
            Qt.DockWidgetArea.BottomDockWidgetArea,
        )
        self._thumbnails.set_horizontal_mode(horizontal)

    def _on_thumbs_dock_toggled(self, checked: bool) -> None:
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._thumbnails.setVisible(checked)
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

    def set_thumbnails_visible(self, visible: bool) -> None:
        """Show or hide the thumbnail dock and keep toggle button synced."""
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._thumbnails.setVisible(visible)
            self._thumbs_dock.setVisible(visible)
            self._toggle_thumbs_btn.blockSignals(True)
            self._toggle_thumbs_btn.setChecked(visible)
            self._toggle_thumbs_btn.blockSignals(False)
        finally:
            self._syncing_docks = False

    def set_properties_visible(self, visible: bool) -> None:
        """Show or hide the Properties dock and keep toggle button synced."""
        if self._syncing_docks:
            return
        self._syncing_docks = True
        try:
            self._properties_panel.setVisible(visible)
            self._props_dock.setVisible(visible)
            self._toggle_props_btn.blockSignals(True)
            self._toggle_props_btn.setChecked(visible)
            self._toggle_props_btn.blockSignals(False)
        finally:
            self._syncing_docks = False

    def set_mode(self, mode: ViewerMode) -> None:
        """Set the active canvas interaction mode."""
        self._canvas.set_mode(mode)
        btn = self._mode_buttons.get(mode)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    def set_calibration(self, calibration: ScaleCalibration) -> None:
        """Apply ``calibration`` as active document scale without recalculating existing items."""
        self._session.set_default_calibration(calibration, update_existing=False)
        self._canvas.set_calibration(calibration)
        self._sync_scale_controls(calibration)
        self._refresh_doc_info()

    def set_default_file_scale(
        self,
        calibration: ScaleCalibration,
        *,
        update_existing: bool = True,
    ) -> None:
        """Persist ``calibration`` on the session and optionally recalculate existing overlays."""
        self._session.set_default_calibration(calibration, update_existing=update_existing)
        self._canvas.set_calibration(calibration)
        self._sync_scale_controls(calibration)
        self._reload_current_page_overlays()
        if self._editing_target is not None:
            kind, uid = self._editing_target
            self._canvas.select_overlay(kind, uid)
            if kind == "measurement":
                meas = self._session.get_measurement(uid)
                if meas is not None:
                    self._load_measurement_into_controls(meas.spec)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def set_unit(self, unit: MeasureUnit) -> None:
        """Set the active measurement display unit."""
        self._session.set_unit(unit)
        self._canvas.set_unit(unit)
        idx = self._unit_combo.findData(unit)
        if idx >= 0 and self._unit_combo.currentIndex() != idx:
            self._unit_combo.blockSignals(True)
            self._unit_combo.setCurrentIndex(idx)
            self._unit_combo.blockSignals(False)

    def go_to_page(self, index_0based: int) -> None:
        """Navigate to ``index_0based`` if valid."""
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

    def add_measurement(self, spec: MeasurementSpec) -> int:
        """Add a measurement spec to the session and render its overlay if visible."""
        if self._session.page_count == 0:
            raise InvalidInputError("No PDF document is currently open.")
        page_idx = max(0, min(self._session.page_count - 1, spec.page_number - 1))
        page_uid = self._session.page_uid_at(page_idx)
        entry = self._session.add_measurement(page_uid, spec, uses_default_scale=True)
        if page_idx == self._current_page_index:
            self._canvas.add_measurement_overlay(entry.uid, entry.spec)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return entry.uid

    def add_stamp(self, spec: StampSpec) -> int:
        """Add a stamp spec to the session and render its transformable overlay if visible."""
        if self._session.page_count == 0:
            raise InvalidInputError("No PDF document is currently open.")
        page_idx = max(0, min(self._session.page_count - 1, spec.placement.page_number - 1))
        page_uid = self._session.page_uid_at(page_idx)
        entry = self._session.add_stamp(page_uid, spec)
        if page_idx == self._current_page_index:
            self._canvas.add_stamp_overlay(entry.uid, entry.spec)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()
        return entry.uid

    def edit_element(self, kind: str, uid: int) -> None:
        """Open the Properties panel in live-edit mode for ``(kind, uid)``."""
        if kind == "stamp":
            entry = self._session.get_stamp(uid)
            if entry is None:
                return
            self._editing_target = ("stamp", uid)
            self._load_stamp_into_controls(entry.spec)
        elif kind == "measurement":
            meas = self._session.get_measurement(uid)
            if meas is None:
                return
            self._editing_target = ("measurement", uid)
            self._load_measurement_into_controls(meas.spec)
        else:
            return

        self._canvas.select_overlay(kind, uid)
        self._update_edit_mode_ui()
        self.set_properties_visible(True)

    def rotate_current_page(self, degrees: int = 90) -> None:
        """Rotate the current page in memory without modifying the source file on disk."""
        if self._session.page_count == 0:
            return
        self._session.rotate_page(self._current_page_index, degrees)
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_save_button_label()
        self._refresh_doc_info()

    def delete_current_page(self) -> None:
        """Delete the current page in memory without modifying the source file on disk."""
        if self._session.page_count <= 1:
            return
        try:
            new_idx = self._session.delete_page(self._current_page_index)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self._current_page_index = new_idx
        self._editing_target = None
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_doc_controls()
        self._update_edit_mode_ui()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def move_current_page(self, delta: int) -> None:
        """Move the current page up/down in memory without modifying the source file on disk."""
        if self._session.page_count == 0:
            return
        new_idx = self._session.move_page(self._current_page_index, delta)
        if new_idx == self._current_page_index:
            return
        self._current_page_index = new_idx
        self._refresh_thumbnails()
        self._load_current_page()
        self._update_doc_controls()
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def clear_overlays(self) -> None:
        """Remove all staged measurements and stamps from the session."""
        self._session.clear_overlays()
        self._canvas.clear_overlays()
        self._editing_target = None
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
        """Write a non-destructive copy of the current session state to ``output_path``."""
        return self._session.save_copy(
            Path(output_path),
            flatten=flatten,
            allow_overwrite=allow_overwrite,
        )

    # ------------------------------------------------------------------
    # Drag & drop on tab
    # ------------------------------------------------------------------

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

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        """Open a dropped local PDF file in the session."""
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

    def _load_current_page(self) -> None:
        if self._session.page_count == 0:
            return
        page = self._session.get_pymupdf_page(self._current_page_index)
        self._canvas.set_page(page, self._doc_key(), self._current_page_index, self._tile_cache)
        self._reload_current_page_overlays()

    def _reload_current_page_overlays(self) -> None:
        self._canvas.clear_overlays()
        if self._session.page_count == 0:
            return
        page_uid = self._session.page_uid_at(self._current_page_index)
        for meas in self._session.measurements_for_page(page_uid):
            self._canvas.add_measurement_overlay(meas.uid, meas.spec)
        for stamp in self._session.stamps_for_page(page_uid):
            self._canvas.add_stamp_overlay(stamp.uid, stamp.spec)

    def _sync_scale_controls(self, calibration: ScaleCalibration) -> None:
        self._active_scale_value.setText(calibration.label)
        self._scale_combo.blockSignals(True)
        matched = False
        if calibration.scale_ratio is not None:
            for i in range(self._scale_combo.count()):
                data = self._scale_combo.itemData(i)
                if isinstance(data, (int, float)) and abs(data - calibration.scale_ratio) < 1e-6:
                    self._scale_combo.setCurrentIndex(i)
                    matched = True
                    break
        if not matched:
            self._scale_combo.setCurrentIndex(self._scale_combo.count() - 1)
        self._scale_combo.blockSignals(False)

    def _update_save_button_label(self) -> None:
        base = self._t("viewer_save_copy")
        suffix = " *" if self._session.is_dirty else ""
        self._save_btn.setText(f"{base}{suffix}")

    def _update_doc_controls(self) -> None:
        count = self._session.page_count
        has_doc = count > 0
        self._save_btn.setEnabled(has_doc)
        self._prev_btn.setEnabled(has_doc and self._current_page_index > 0)
        self._next_btn.setEnabled(has_doc and self._current_page_index < count - 1)
        self._zoom_in_btn.setEnabled(has_doc)
        self._zoom_out_btn.setEnabled(has_doc)
        self._fit_width_btn.setEnabled(has_doc)
        self._fit_page_btn.setEnabled(has_doc)

        self._page_spin.blockSignals(True)
        self._page_spin.setEnabled(has_doc)
        self._page_spin.setMaximum(max(1, count))
        self._page_spin.setValue(self._current_page_index + 1 if has_doc else 1)
        self._page_spin.blockSignals(False)
        self._page_total_label.setText(f"/ {count}")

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

    def _refresh_overlays_list(self) -> None:
        self._overlays_list.clear()
        for meas in self._session.all_measurements():
            disp_idx = self._session.display_index_for_uid(meas.page_uid)
            page_num = (disp_idx + 1) if disp_idx is not None else meas.spec.page_number
            val = evaluate_measurement(meas.spec)
            shown = meas.spec.label_override if meas.spec.label_override else val.formatted
            label = f"P{page_num} | {meas.spec.kind.value}: {shown}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, ("measurement", meas.uid))
            self._overlays_list.addItem(item)
        for stamp in self._session.all_stamps():
            disp_idx = self._session.display_index_for_uid(stamp.page_uid)
            page_num = (disp_idx + 1) if disp_idx is not None else stamp.spec.placement.page_number
            label = f"P{page_num} | {_stamp_display_label(stamp.spec, self._lang)}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, ("stamp", stamp.uid))
            self._overlays_list.addItem(item)

    def _update_edit_mode_ui(self) -> None:
        if self._editing_target is None:
            title = self._t("viewer_props_title")
            self._props_title_label.setText(title)
            self._props_dock.setWindowTitle(title)
            self._edit_banner.setVisible(False)
            self._meas_edit_group.setVisible(False)
            self._stamp_group.setVisible(True)
            return

        kind, _uid = self._editing_target
        self._edit_banner.setVisible(True)
        if kind == "stamp":
            title = self._t("viewer_props_edit_stamp")
            self._props_title_label.setText(title)
            self._props_dock.setWindowTitle(title)
            self._edit_banner_lbl.setText(title)
            self._meas_edit_group.setVisible(False)
            self._stamp_group.setVisible(True)
        else:
            title = self._t("viewer_props_edit_measurement")
            self._props_title_label.setText(title)
            self._props_dock.setWindowTitle(title)
            self._edit_banner_lbl.setText(title)
            self._meas_edit_group.setVisible(True)
            self._stamp_group.setVisible(False)

    def _exit_edit_mode(self) -> None:
        self._editing_target = None
        self._update_edit_mode_ui()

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

    def _load_measurement_into_controls(self, spec: MeasurementSpec) -> None:
        self._syncing_controls = True
        try:
            u_idx = self._meas_unit_combo.findData(spec.unit)
            if u_idx >= 0:
                self._meas_unit_combo.setCurrentIndex(u_idx)
            self._meas_label_edit.setText(spec.label_override or "")
            self._meas_width_spin.setValue(float(spec.line_width))

            supports_ref = spec.kind in (MeasurementKind.DISTANCE, MeasurementKind.POLYLINE)
            self._meas_ref_lbl.setVisible(supports_ref)
            self._meas_ref_spin.setVisible(supports_ref)
            self._meas_apply_scale_btn.setVisible(supports_ref)
            if supports_ref:
                val = evaluate_measurement(spec)
                self._meas_ref_spin.setValue(max(0.001, val.value_in_unit))
                self._meas_ref_spin.setSuffix(f" {spec.unit.value}")
        finally:
            self._syncing_controls = False

    def _on_zoom_changed(self, factor: float) -> None:
        self._zoom_label.setText(f"{round(factor * 100)}%")

    def _on_open_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("dialog_open_pdf"),
            "",
            self._t("filter_pdf"),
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
            self,
            self._t("dialog_save_pdf"),
            "",
            self._t("filter_pdf"),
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
        if isinstance(data, (int, float)):
            cal = ScaleCalibration.from_ratio(float(data))
        else:
            cal = self._session.default_calibration
        self.set_default_file_scale(cal, update_existing=True)

    def _on_unit_changed(self, _index: int) -> None:
        unit = self._unit_combo.currentData()
        if isinstance(unit, MeasureUnit):
            self._session.set_unit(unit)
            self._canvas.set_unit(unit)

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
        new_unit = unit_data if isinstance(unit_data, MeasureUnit) else entry.spec.unit
        raw_label = self._meas_label_edit.text().strip()
        new_label = raw_label if raw_label else None
        new_width = float(self._meas_width_spin.value())

        updated = replace(
            entry.spec,
            unit=new_unit,
            label_override=new_label,
            line_width=new_width,
        )
        self._session.update_measurement(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_measurement_overlay(uid, updated)
        if updated.kind is MeasurementKind.DISTANCE:
            self._meas_ref_spin.setSuffix(f" {new_unit.value}")
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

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
        kind = kind_data if isinstance(kind_data, StampKind) else entry.spec.kind
        new_placement = replace(
            entry.spec.placement,
            width=float(self._stamp_width_spin.value()),
            height=float(self._stamp_height_spin.value()),
            rotation=float(self._stamp_rot_spin.value()),
            opacity=self._stamp_opacity_spin.value() / 100.0,
        )

        if kind is StampKind.PRESET:
            preset_data = self._stamp_preset_combo.currentData()
            preset = preset_data if isinstance(preset_data, StampPreset) else StampPreset.APPROVED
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
            )

        self._session.update_stamp(uid, updated)
        if entry.page_uid == self._current_page_uid():
            self._canvas.update_stamp_overlay(uid, updated)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_browse_stamp_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("dialog_open_images"),
            "",
            self._t("filter_stamp_images"),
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
            return StampSpec(
                kind=StampKind.PRESET,
                placement=placement,
                preset=preset if isinstance(preset, StampPreset) else StampPreset.APPROVED,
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

    def _on_canvas_measurement_changed(self, uid: int, updated_spec: object) -> None:
        if not isinstance(updated_spec, MeasurementSpec):
            return
        if self._session.get_measurement(uid) is None:
            return
        self._session.update_measurement(uid, updated_spec)
        if self._editing_target == ("measurement", uid):
            self._load_measurement_into_controls(updated_spec)
        self._refresh_overlays_list()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_canvas_stamp_changed(self, uid: int, updated_spec: object) -> None:
        if not isinstance(updated_spec, StampSpec):
            return
        if self._session.get_stamp(uid) is None:
            return
        self._session.update_stamp(uid, updated_spec)
        if self._editing_target == ("stamp", uid):
            self._load_stamp_into_controls(updated_spec)
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_canvas_element_selected(self, kind: str, uid: int) -> None:
        # Highlight matching row in the overlays list without opening properties automatically.
        for row in range(self._overlays_list.count()):
            item = self._overlays_list.item(row)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == (kind, uid):
                self._overlays_list.blockSignals(True)
                self._overlays_list.setCurrentRow(row)
                self._overlays_list.blockSignals(False)
                break

    def _on_overlay_list_double_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, uid = data
        if isinstance(kind, str) and isinstance(uid, int):
            self.edit_element(kind, uid)

    def _on_delete_selected_overlay(self) -> None:
        item = self._overlays_list.currentItem()
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, uid = data
        removed = False
        if kind == "measurement":
            removed = self._session.remove_measurement(uid)
        elif kind == "stamp":
            removed = self._session.remove_stamp(uid)
        if removed:
            self._canvas.remove_overlay(kind, uid)
            if self._editing_target == (kind, uid):
                self._editing_target = None
                self._update_edit_mode_ui()
            self._refresh_overlays_list()
            self._update_save_button_label()
            self._refresh_doc_info()

    def _current_page_uid(self) -> int | None:
        if self._session.page_count == 0:
            return None
        return self._session.page_uid_at(self._current_page_index)

    # ------------------------------------------------------------------
    # Thumbnail quick-edit actions (in-memory, NO save dialog!)
    # ------------------------------------------------------------------

    def _on_thumb_rotate(self, page_num: int, angle: int) -> None:
        idx = page_num - 1
        if idx < 0 or idx >= self._session.page_count:
            return
        self._session.rotate_page(idx, angle)
        self._refresh_thumbnails()
        if idx == self._current_page_index:
            self._load_current_page()
        self._update_save_button_label()
        self._refresh_doc_info()

    def _on_thumb_move(self, page_num: int, delta: int) -> None:
        idx = page_num - 1
        if idx < 0 or idx >= self._session.page_count:
            return
        new_idx = self._session.move_page(idx, delta)
        if new_idx == idx:
            return
        self._current_page_index = new_idx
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
        try:
            new_idx = self._session.delete_page(idx)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self._current_page_index = new_idx
        self._editing_target = None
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
        if isinstance(result, OperationResult) and self._on_result is not None:
            self._on_result(result)

    def _on_worker_failed(self, error_message: str) -> None:
        self._active_worker = None
        self._emit_error(error_message)

    def _emit_error(self, message: str) -> None:
        if self._on_error is not None:
            self._on_error(message)
        else:
            QMessageBox.warning(self, self._t("error_title"), message)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Release open PDF document handle and cached pixmaps on widget close."""
        self.close_document()
        super().closeEvent(event)
