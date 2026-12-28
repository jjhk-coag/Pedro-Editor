"""Interactive A1/A0 PDF Viewer & Editor tab with tiled rendering, measuring, and stamping."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Callable
from pathlib import Path

import pymupdf
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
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
    QScrollArea,
    QSpinBox,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core import (
    FlattenConfig,
    FlattenMode,
    InvalidInputError,
    MeasurementSpec,
    MeasureUnit,
    OperationResult,
    OperationStatus,
    Point2D,
    ScaleCalibration,
    StampKind,
    StampPlacement,
    StampPreset,
    StampSpec,
    apply_measurements,
    apply_stamps,
    atomic_output_path,
    delete_pages,
    ensure_safe_output_path,
    evaluate_measurement,
    flatten_pdf,
    get_preset_stamp_text,
    open_pdf,
    reorder_pages,
    rotate_pages,
)
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.viewer.canvas import PdfCanvasView, ViewerMode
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
    """Tab widget combining tiled PDF viewer, thumbnail sidebar, measuring, and stamping."""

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

        self._doc: pymupdf.Document | None = None
        self._doc_path: Path | None = None
        self._doc_key: str = ""
        self._current_page_index: int = 0
        self._tile_cache = PdfTileCache()

        self._calibration: ScaleCalibration = ScaleCalibration.from_ratio(1.0)
        self._unit: MeasureUnit = MeasureUnit.M
        self._measurements: list[MeasurementSpec] = []
        self._stamps: list[StampSpec] = []

        self._build_ui()
        self._connect_signals()
        self.retranslate_ui(self._lang)
        self._update_doc_controls()
        self._update_stamp_kind_ui()

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Row 1: file / page nav / zoom toolbar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self._open_btn = QPushButton()
        self._save_btn = QPushButton()
        self._flatten_save_cb = QCheckBox()
        top_bar.addWidget(self._open_btn)
        top_bar.addWidget(self._save_btn)
        top_bar.addWidget(self._flatten_save_cb)

        top_bar.addSpacing(12)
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
        root.addLayout(top_bar)

        # Row 2: tool mode toolbar
        tool_bar = QHBoxLayout()
        tool_bar.setSpacing(4)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_buttons: dict[ViewerMode, QToolButton] = {}
        for mode in (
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
        self._mode_buttons[ViewerMode.PAN].setChecked(True)
        tool_bar.addStretch(1)
        self._doc_info_label = QLabel()
        tool_bar.addWidget(self._doc_info_label)
        root.addLayout(tool_bar)

        # Main 3-pane splitter: thumbnails | canvas | inspector
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self._thumbnails = ThumbnailSidebar(self._lang)
        self._canvas = PdfCanvasView()
        inspector_scroll = self._build_inspector()

        splitter.addWidget(self._thumbnails)
        splitter.addWidget(self._canvas)
        splitter.addWidget(inspector_scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([185, 680, 290])
        root.addWidget(splitter, stretch=1)

    def _build_inspector(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(260)
        scroll.setMaximumWidth(340)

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
            label = f"1:{int(ratio)}"
            self._scale_combo.addItem(label, ratio)
        self._scale_combo.addItem("Custom", None)
        scale_form.addRow(self._scale_preset_lbl, self._scale_combo)

        self._active_scale_lbl = QLabel()
        self._active_scale_value = QLabel(self._calibration.label)
        scale_form.addRow(self._active_scale_lbl, self._active_scale_value)

        self._unit_lbl = QLabel()
        self._unit_combo = QComboBox()
        self._unit_combo.addItem("m", MeasureUnit.M)
        self._unit_combo.addItem("cm", MeasureUnit.CM)
        self._unit_combo.addItem("mm", MeasureUnit.MM)
        scale_form.addRow(self._unit_lbl, self._unit_combo)
        layout.addWidget(self._scale_group)

        # Stamp builder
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
        self._stamp_width_spin.setRange(24.0, 1200.0)
        self._stamp_width_spin.setValue(180.0)
        self._stamp_width_spin.setSuffix(" pt")
        self._stamp_height_spin = QDoubleSpinBox()
        self._stamp_height_spin.setRange(16.0, 800.0)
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
        self._overlays_list.setMinimumHeight(110)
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
        return scroll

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

        for mode, btn in self._mode_buttons.items():
            btn.clicked.connect(lambda checked, m=mode: self.set_mode(m) if checked else None)

        self._thumbnails.page_selected.connect(self.go_to_page)
        self._thumbnails.rotate_requested.connect(self._on_thumb_rotate)
        self._thumbnails.move_requested.connect(self._on_thumb_move)
        self._thumbnails.delete_requested.connect(self._on_thumb_delete)

        self._scale_combo.currentIndexChanged.connect(self._on_scale_preset_changed)
        self._unit_combo.currentIndexChanged.connect(self._on_unit_changed)

        self._stamp_kind_combo.currentIndexChanged.connect(self._update_stamp_kind_ui)
        self._stamp_image_browse_btn.clicked.connect(self._on_browse_stamp_image)

        self._delete_overlay_btn.clicked.connect(self._on_delete_selected_overlay)
        self._clear_overlays_btn.clicked.connect(self.clear_overlays)

        self._canvas.calibration_segment_picked.connect(self._on_calibration_segment_picked)
        self._canvas.measurement_created.connect(self.add_measurement)
        self._canvas.stamp_place_requested.connect(self._on_stamp_place_requested)
        self._canvas.stamp_moved.connect(self._on_stamp_moved)

    # ------------------------------------------------------------------
    # i18n
    # ------------------------------------------------------------------

    def retranslate_ui(self, lang: str) -> None:
        """Retranslate all viewer labels, buttons, and preset combos to ``lang``."""
        self._lang = lang if lang in ("pl", "en") else "en"
        self._open_btn.setText(self._t("viewer_open_pdf"))
        self._save_btn.setText(self._t("viewer_save_copy"))
        self._flatten_save_cb.setText(self._t("viewer_flatten_on_save"))
        self._fit_width_btn.setText(self._t("viewer_fit_width"))
        self._fit_page_btn.setText(self._t("viewer_fit_page"))

        mode_keys = {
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

        self._scale_group.setTitle(self._t("viewer_scale_group"))
        self._scale_preset_lbl.setText(self._t("viewer_scale_preset"))
        self._active_scale_lbl.setText(self._t("viewer_scale_active"))
        self._unit_lbl.setText(self._t("viewer_unit"))

        custom_idx = self._scale_combo.count() - 1
        if custom_idx >= 0 and self._scale_combo.itemData(custom_idx) is None:
            self._scale_combo.setItemText(custom_idx, self._t("viewer_scale_custom"))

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

        self._refresh_doc_info()
        self._refresh_overlays_list()

    # ------------------------------------------------------------------
    # Public API (usable by UI & headless tests)
    # ------------------------------------------------------------------

    @property
    def document_path(self) -> Path | None:
        """Path of the currently opened PDF document, if any."""
        return self._doc_path

    @property
    def page_count(self) -> int:
        """Number of pages in the currently opened PDF document."""
        return self._doc.page_count if self._doc is not None else 0

    @property
    def current_page_index(self) -> int:
        """Current 0-based page index."""
        return self._current_page_index

    @property
    def calibration(self) -> ScaleCalibration:
        """Active measurement scale calibration."""
        return self._calibration

    @property
    def unit(self) -> MeasureUnit:
        """Active measurement display unit."""
        return self._unit

    @property
    def measurements(self) -> tuple[MeasurementSpec, ...]:
        """Tuple of currently staged measurement specifications."""
        return tuple(self._measurements)

    @property
    def stamps(self) -> tuple[StampSpec, ...]:
        """Tuple of currently staged stamp specifications."""
        return tuple(self._stamps)

    def open_document(self, path: Path | str, password: str | None = None) -> int:
        """Open ``path`` for tiled viewing, returning the page count."""
        target = Path(path)
        new_doc = open_pdf(target, password=password)
        self.close_document()
        self._doc = new_doc
        self._doc_path = target.resolve()
        self._doc_key = f"{self._doc_path}:{uuid.uuid4().hex}"
        self._current_page_index = 0

        self._thumbnails.populate(self._doc, self._doc_key, self._tile_cache)
        self._load_current_page()
        self._canvas.fit_page()
        self._update_doc_controls()
        self._refresh_doc_info()
        return self._doc.page_count

    def close_document(self) -> None:
        """Close the active PDF handle and clear caches cleanly (safe on Windows)."""
        self._canvas.clear_page()
        self._thumbnails.clear()
        self._measurements.clear()
        self._stamps.clear()
        self._overlays_list.clear()
        self._tile_cache.clear()
        if self._doc is not None:
            self._doc.close()
            self._doc = None
        self._doc_path = None
        self._doc_key = ""
        self._current_page_index = 0
        self._update_doc_controls()
        self._refresh_doc_info()

    def set_mode(self, mode: ViewerMode) -> None:
        """Set the active canvas interaction mode."""
        self._canvas.set_mode(mode)
        btn = self._mode_buttons.get(mode)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    def set_calibration(self, calibration: ScaleCalibration) -> None:
        """Apply ``calibration`` to both the tab state and canvas."""
        self._calibration = calibration
        self._canvas.set_calibration(calibration)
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

    def set_unit(self, unit: MeasureUnit) -> None:
        """Set the active measurement display unit."""
        self._unit = unit
        self._canvas.set_unit(unit)
        idx = self._unit_combo.findData(unit)
        if idx >= 0 and self._unit_combo.currentIndex() != idx:
            self._unit_combo.blockSignals(True)
            self._unit_combo.setCurrentIndex(idx)
            self._unit_combo.blockSignals(False)

    def go_to_page(self, index_0based: int) -> None:
        """Navigate to ``index_0based`` if valid."""
        if self._doc is None:
            return
        if index_0based < 0 or index_0based >= self._doc.page_count:
            return
        if index_0based == self._current_page_index and self._canvas.page_item is not None:
            return
        self._current_page_index = index_0based
        self._load_current_page()
        self._thumbnails.select_page(index_0based)
        self._update_doc_controls()
        self._refresh_doc_info()

    def add_measurement(self, spec: MeasurementSpec) -> None:
        """Add a measurement spec and render its overlay if on the visible page."""
        idx = len(self._measurements)
        self._measurements.append(spec)
        if spec.page_number == self._current_page_index + 1:
            self._canvas.add_measurement_overlay(spec, idx)
        self._refresh_overlays_list()

    def add_stamp(self, spec: StampSpec) -> None:
        """Add a stamp spec and render its movable overlay if on the visible page."""
        idx = len(self._stamps)
        self._stamps.append(spec)
        if spec.placement.page_number == self._current_page_index + 1:
            self._canvas.add_stamp_overlay(spec, idx)
        self._refresh_overlays_list()

    def clear_overlays(self) -> None:
        """Remove all staged measurements and stamps."""
        self._measurements.clear()
        self._stamps.clear()
        self._canvas.clear_overlays()
        self._refresh_overlays_list()

    def save_annotated_copy(
        self,
        output_path: Path,
        *,
        flatten: bool = False,
        allow_overwrite: bool = False,
    ) -> OperationResult:
        """Write a non-destructive copy with staged overlays and optional flattening."""
        if self._doc_path is None:
            raise InvalidInputError("No PDF document is currently open.")

        input_path = self._doc_path
        resolved_output = ensure_safe_output_path(
            Path(output_path),
            [input_path],
            allow_overwrite=allow_overwrite,
        )

        measurements = list(self._measurements)
        stamps = list(self._stamps)

        steps: list[str] = []
        if measurements:
            steps.append("measurements")
        if stamps:
            steps.append("stamps")
        if flatten:
            steps.append("flatten")

        if not steps:
            with atomic_output_path(resolved_output) as tmp_path:
                shutil.copy2(input_path, tmp_path)
            return OperationResult(
                operation="save_annotated_copy",
                input_paths=(input_path,),
                output_paths=(resolved_output,),
                status=OperationStatus.SUCCESS,
                metrics={"steps_executed": 0, "measurements_applied": 0, "stamps_applied": 0},
            )

        temp_files: list[Path] = []
        current_in = input_path
        last_result: OperationResult | None = None
        try:
            for idx, step in enumerate(steps):
                is_last = idx == len(steps) - 1
                if is_last:
                    step_out = resolved_output
                    step_overwrite = allow_overwrite
                else:
                    step_out = resolved_output.parent / (
                        f".{resolved_output.stem}.tmp.{uuid.uuid4().hex}.pdf"
                    )
                    temp_files.append(step_out)
                    step_overwrite = True

                if step == "measurements":
                    last_result = apply_measurements(
                        current_in,
                        step_out,
                        measurements,
                        allow_overwrite=step_overwrite,
                    )
                elif step == "stamps":
                    last_result = apply_stamps(
                        current_in,
                        step_out,
                        stamps,
                        allow_overwrite=step_overwrite,
                    )
                elif step == "flatten":
                    last_result = flatten_pdf(
                        current_in,
                        step_out,
                        FlattenConfig(
                            mode=FlattenMode.VECTOR,
                            allow_overwrite=step_overwrite,
                        ),
                    )
                current_in = step_out
        finally:
            for tmp in temp_files:
                tmp.unlink(missing_ok=True)

        assert last_result is not None
        merged_metrics = dict(last_result.metrics)
        merged_metrics["measurements_applied"] = len(measurements)
        merged_metrics["stamps_applied"] = len(stamps)
        merged_metrics["flattened"] = flatten
        return OperationResult(
            operation=last_result.operation,
            input_paths=(input_path,),
            output_paths=(resolved_output,),
            status=last_result.status,
            warnings=last_result.warnings,
            metrics=merged_metrics,
        )

    # ------------------------------------------------------------------
    # Internal helpers & slots
    # ------------------------------------------------------------------

    def _load_current_page(self) -> None:
        if self._doc is None:
            return
        page = self._doc[self._current_page_index]
        self._canvas.set_page(page, self._doc_key, self._current_page_index, self._tile_cache)
        page_num = self._current_page_index + 1
        for idx, spec in enumerate(self._measurements):
            if spec.page_number == page_num:
                self._canvas.add_measurement_overlay(spec, idx)
        for idx, spec in enumerate(self._stamps):
            if spec.placement.page_number == page_num:
                self._canvas.add_stamp_overlay(spec, idx)

    def _update_doc_controls(self) -> None:
        has_doc = self._doc is not None and self._doc.page_count > 0
        count = self._doc.page_count if self._doc is not None else 0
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
        if self._doc is None or self._doc_path is None:
            self._doc_info_label.setText(self._t("viewer_no_document"))
            return
        page = self._doc[self._current_page_index]
        w_mm = page.rect.width * 25.4 / 72.0
        h_mm = page.rect.height * 25.4 / 72.0
        self._doc_info_label.setText(f"{self._doc_path.name} — {w_mm:.0f} × {h_mm:.0f} mm")

    def _refresh_overlays_list(self) -> None:
        self._overlays_list.clear()
        for idx, spec in enumerate(self._measurements):
            val = evaluate_measurement(spec)
            label = f"P{spec.page_number} | {spec.kind.value}: {val.formatted}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, ("measurement", idx))
            self._overlays_list.addItem(item)
        for idx, spec in enumerate(self._stamps):
            label = f"P{spec.placement.page_number} | {_stamp_display_label(spec, self._lang)}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, ("stamp", idx))
            self._overlays_list.addItem(item)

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
        if self._doc_path is None:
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
        data = self._scale_combo.currentData()
        if isinstance(data, (int, float)):
            self._calibration = ScaleCalibration.from_ratio(float(data))
            self._canvas.set_calibration(self._calibration)
            self._active_scale_value.setText(self._calibration.label)

    def _on_unit_changed(self, _index: int) -> None:
        unit = self._unit_combo.currentData()
        if isinstance(unit, MeasureUnit):
            self._unit = unit
            self._canvas.set_unit(unit)

    def _on_calibration_segment_picked(self, p1: Point2D, p2: Point2D) -> None:
        length, ok = QInputDialog.getDouble(
            self,
            self._t("viewer_calibrate_dialog_title"),
            self._t("viewer_calibrate_dialog_prompt").format(unit=self._unit.value),
            1.0,
            0.0001,
            1_000_000.0,
            3,
        )
        if not ok:
            return
        try:
            cal = ScaleCalibration.from_reference_segment(p1, p2, length, self._unit)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        self.set_calibration(cal)
        self.set_mode(ViewerMode.DISTANCE)

    def _on_browse_stamp_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("dialog_open_images"),
            "",
            self._t("filter_stamp_images"),
        )
        if path:
            self._stamp_image_edit.setText(path)

    def _build_stamp_spec(self, pt: Point2D) -> StampSpec | None:
        kind = self._stamp_kind_combo.currentData()
        if not isinstance(kind, StampKind):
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
        if self._doc is None:
            return
        try:
            spec = self._build_stamp_spec(pt)
        except Exception as exc:
            self._emit_error(str(exc))
            return
        if spec is not None:
            self.add_stamp(spec)

    def _on_stamp_moved(self, index: int, updated_spec: object) -> None:
        if 0 <= index < len(self._stamps) and isinstance(updated_spec, StampSpec):
            self._stamps[index] = updated_spec

    def _on_delete_selected_overlay(self) -> None:
        item = self._overlays_list.currentItem()
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, idx = data
        if kind == "measurement" and 0 <= idx < len(self._measurements):
            self._measurements.pop(idx)
        elif kind == "stamp" and 0 <= idx < len(self._stamps):
            self._stamps.pop(idx)
        self._load_current_page()
        self._refresh_overlays_list()

    # ------------------------------------------------------------------
    # Thumbnail quick-edit actions (always non-destructive)
    # ------------------------------------------------------------------

    def _prompt_save_path(self) -> Path | None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._t("dialog_save_pdf"),
            "",
            self._t("filter_pdf"),
        )
        return Path(path) if path else None

    def _on_thumb_rotate(self, page_num: int, angle: int) -> None:
        if self._doc_path is None:
            return
        out_path = self._prompt_save_path()
        if out_path is None:
            return
        in_path = self._doc_path
        self._start_worker(lambda: rotate_pages(in_path, out_path, angle, pages=str(page_num)))

    def _on_thumb_move(self, page_num: int, delta: int) -> None:
        if self._doc_path is None or self._doc is None:
            return
        target_idx = (page_num - 1) + delta
        if target_idx < 0 or target_idx >= self._doc.page_count:
            return
        out_path = self._prompt_save_path()
        if out_path is None:
            return
        order = list(range(1, self._doc.page_count + 1))
        src_idx = page_num - 1
        order[src_idx], order[target_idx] = order[target_idx], order[src_idx]
        in_path = self._doc_path
        self._start_worker(lambda: reorder_pages(in_path, out_path, order))

    def _on_thumb_delete(self, page_num: int) -> None:
        if self._doc_path is None or self._doc is None or self._doc.page_count <= 1:
            return
        out_path = self._prompt_save_path()
        if out_path is None:
            return
        in_path = self._doc_path
        self._start_worker(lambda: delete_pages(in_path, out_path, str(page_num)))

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
