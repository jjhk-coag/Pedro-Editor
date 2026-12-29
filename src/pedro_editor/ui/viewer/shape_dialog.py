"""Dialog for creating vector shapes by exact real-world or PDF-point dimensions."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core.custom_shapes import CustomShapeDefinition
from pedro_editor.core.measure import MeasureUnit, ScaleCalibration
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr

_MM_PER_UNIT: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
}


def compute_shape_size_pt(
    width_val: float,
    height_val: float,
    unit_str: str,
    calibration: ScaleCalibration,
) -> tuple[float, float]:
    """Convert ``(width_val, height_val)`` in ``unit_str`` (``m/cm/mm/pt``) to PDF points."""
    w = max(0.001, float(width_val))
    h = max(0.001, float(height_val))
    if unit_str == "pt":
        return (w, h)
    factor = _MM_PER_UNIT.get(unit_str, 1000.0)
    w_pt = (w * factor) / calibration.mm_per_point
    h_pt = (h * factor) / calibration.mm_per_point
    return (max(4.0, w_pt), max(4.0, h_pt))


class ExactShapeDialog(QDialog):
    """Modal dialog letting the user insert a scaled shape by exact dimensions."""

    def __init__(
        self,
        calibration: ScaleCalibration,
        default_unit: MeasureUnit = MeasureUnit.M,
        custom_shapes: Sequence[CustomShapeDefinition] = (),
        lang: str = DEFAULT_LANGUAGE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._calibration = calibration
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._custom_shapes = list(custom_shapes)
        self.setWindowTitle(tr("shape_dlg_title", self._lang))
        self.resize(360, 260)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._kind_combo = QComboBox()
        self._kind_combo.addItem(tr("shape_rect", self._lang), ("rect", 0, None))
        self._kind_combo.addItem(tr("shape_square", self._lang), ("square", 0, None))
        self._kind_combo.addItem(tr("shape_ellipse", self._lang), ("ellipse", 0, None))
        self._kind_combo.addItem(tr("shape_circle", self._lang), ("circle", 0, None))
        self._kind_combo.addItem(tr("shape_polygon", self._lang), ("polygon", 5, None))
        self._kind_combo.addItem(tr("shape_cloud", self._lang), ("cloud", 0, None))
        for cs in self._custom_shapes:
            self._kind_combo.addItem(f"★ {cs.name}", ("custom", 0, cs.name))
        form.addRow(tr("shape_dlg_kind", self._lang), self._kind_combo)

        self._sides_lbl = QLabel(tr("shape_dlg_sides", self._lang))
        self._sides_spin = QSpinBox()
        self._sides_spin.setRange(3, 24)
        self._sides_spin.setValue(5)
        form.addRow(self._sides_lbl, self._sides_spin)

        self._unit_combo = QComboBox()
        for u in ("m", "cm", "mm", "pt"):
            self._unit_combo.addItem(u, u)
        u_idx = self._unit_combo.findData(default_unit.value)
        if u_idx >= 0:
            self._unit_combo.setCurrentIndex(u_idx)
        form.addRow(tr("viewer_unit", self._lang), self._unit_combo)

        self._width_spin = QDoubleSpinBox()
        self._width_spin.setRange(0.01, 100_000.0)
        self._width_spin.setDecimals(2)
        self._width_spin.setValue(2.0 if default_unit is MeasureUnit.M else 100.0)
        form.addRow(tr("shape_dlg_width", self._lang), self._width_spin)

        self._height_spin = QDoubleSpinBox()
        self._height_spin.setRange(0.01, 100_000.0)
        self._height_spin.setDecimals(2)
        self._height_spin.setValue(1.2 if default_unit is MeasureUnit.M else 60.0)
        form.addRow(tr("shape_dlg_height", self._lang), self._height_spin)

        self._preview_lbl = QLabel()
        form.addRow(tr("shape_dlg_preview", self._lang), self._preview_lbl)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._kind_combo.currentIndexChanged.connect(self._sync_ui)
        self._unit_combo.currentIndexChanged.connect(self._update_preview)
        self._width_spin.valueChanged.connect(self._on_width_changed)
        self._height_spin.valueChanged.connect(self._update_preview)
        self._sync_ui()

    def _current_kind_tuple(self) -> tuple[str, int, str | None]:
        data = self._kind_combo.currentData()
        if isinstance(data, tuple) and len(data) == 3:
            return (str(data[0]), int(data[1]), data[2])
        return ("rect", 0, None)

    def _sync_ui(self) -> None:
        kind, _sides, _cname = self._current_kind_tuple()
        is_poly = kind == "polygon"
        is_sym = kind in ("square", "circle")
        self._sides_lbl.setVisible(is_poly)
        self._sides_spin.setVisible(is_poly)
        self._height_spin.setEnabled(not is_sym)
        if is_sym:
            self._height_spin.setValue(self._width_spin.value())
        self._update_preview()

    def _on_width_changed(self, value: float) -> None:
        kind, _sides, _cname = self._current_kind_tuple()
        if kind in ("square", "circle"):
            self._height_spin.setValue(value)
        self._update_preview()

    def _update_preview(self) -> None:
        unit_str = str(self._unit_combo.currentData() or "pt")
        w_pt, h_pt = compute_shape_size_pt(
            self._width_spin.value(),
            self._height_spin.value(),
            unit_str,
            self._calibration,
        )
        self._preview_lbl.setText(f"{w_pt:.1f} × {h_pt:.1f} pt ({self._calibration.label})")

    def selected_shape_params(self) -> tuple[str, float, float, int, str | None]:
        """Return ``(kind_key, width_pt, height_pt, sides, custom_shape_name)``."""
        kind, _sides, cname = self._current_kind_tuple()
        unit_str = str(self._unit_combo.currentData() or "pt")
        w_pt, h_pt = compute_shape_size_pt(
            self._width_spin.value(),
            self._height_spin.value(),
            unit_str,
            self._calibration,
        )
        sides = self._sides_spin.value() if kind == "polygon" else 0
        return (kind, w_pt, h_pt, sides, cname)
