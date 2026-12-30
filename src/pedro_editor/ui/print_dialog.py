"""PDF print dialog with live sheet preview and page/scaling/color options."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QCloseEvent, QImage, QPageLayout, QPainter, QPixmap
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core.io_utils import open_pdf, parse_page_range
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr


class PdfPrintDialog(QDialog):
    """Bilingual (PL/EN) PDF Print dialog with real-time visual sheet preview."""

    def __init__(
        self,
        pdf_path: Path,
        *,
        current_page_index: int = 0,
        lang: str = DEFAULT_LANGUAGE,
        password: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pdf_path = Path(pdf_path)
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._current_page_index = max(0, int(current_page_index))
        self._doc: pymupdf.Document | None = open_pdf(self._pdf_path, password=password)
        self._preview_pos = 0
        self.setMinimumSize(760, 520)
        self.resize(860, 580)
        self._build_ui()
        self._retranslate_ui()
        self._refresh_preview()

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(14)

        # Left column: print options
        left = QWidget()
        left.setFixedWidth(300)
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(0, 0, 0, 0)
        left_l.setSpacing(10)

        self._general_grp = QGroupBox()
        gen_form = QFormLayout(self._general_grp)
        self._printer_combo = QComboBox()
        printers = QPrinterInfo.availablePrinterNames()
        default_printer = QPrinterInfo.defaultPrinterName()
        for name in printers:
            self._printer_combo.addItem(name, name)
        if default_printer:
            di = self._printer_combo.findData(default_printer)
            if di >= 0:
                self._printer_combo.setCurrentIndex(di)
        self._printer_lbl = QLabel()
        gen_form.addRow(self._printer_lbl, self._printer_combo)

        self._copies_spin = QSpinBox()
        self._copies_spin.setRange(1, 99)
        self._copies_spin.setValue(1)
        self._copies_lbl = QLabel()
        gen_form.addRow(self._copies_lbl, self._copies_spin)

        self._collate_cb = QCheckBox()
        self._collate_cb.setChecked(True)
        gen_form.addRow("", self._collate_cb)
        left_l.addWidget(self._general_grp)

        # Page range
        self._pages_grp = QGroupBox()
        pg_l = QVBoxLayout(self._pages_grp)
        self._rb_all = QRadioButton()
        self._rb_current = QRadioButton()
        self._rb_range = QRadioButton()
        self._rb_all.setChecked(True)
        self._range_edit = QLineEdit()
        self._range_edit.setPlaceholderText("e.g. 1-3,5")
        self._range_edit.setEnabled(False)
        self._rb_range.toggled.connect(self._range_edit.setEnabled)
        pg_l.addWidget(self._rb_all)
        pg_l.addWidget(self._rb_current)
        pg_l.addWidget(self._rb_range)
        pg_l.addWidget(self._range_edit)
        left_l.addWidget(self._pages_grp)

        # Layout & color
        self._layout_grp = QGroupBox()
        lay_form = QFormLayout(self._layout_grp)
        self._orient_combo = QComboBox()
        self._orient_lbl = QLabel()
        lay_form.addRow(self._orient_lbl, self._orient_combo)

        self._scale_combo = QComboBox()
        self._scale_lbl = QLabel()
        lay_form.addRow(self._scale_lbl, self._scale_combo)

        self._color_combo = QComboBox()
        self._color_lbl = QLabel()
        lay_form.addRow(self._color_lbl, self._color_combo)
        left_l.addWidget(self._layout_grp)

        left_l.addStretch(1)

        btn_row = QHBoxLayout()
        self._print_btn = QPushButton()
        self._print_btn.setProperty("primary", True)
        self._print_btn.clicked.connect(self._on_print_clicked)
        self._sys_btn = QPushButton()
        self._sys_btn.clicked.connect(self._on_system_dialog_clicked)
        btn_row.addWidget(self._print_btn)
        btn_row.addWidget(self._sys_btn)
        left_l.addLayout(btn_row)

        root.addWidget(left)

        # Right column: live sheet preview
        right = QWidget()
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(6)

        self._preview_title_lbl = QLabel()
        self._preview_title_lbl.setStyleSheet("font-weight: 600;")
        right_l.addWidget(self._preview_title_lbl)

        self._preview_stage = QLabel()
        self._preview_stage.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_stage.setMinimumSize(360, 380)
        self._preview_stage.setStyleSheet(
            "background-color: #E2E8F0; border: 1px solid #94A3B8; border-radius: 6px;"
        )
        right_l.addWidget(self._preview_stage, stretch=1)

        nav_row = QHBoxLayout()
        self._prev_btn = QPushButton("<")
        self._prev_btn.setFixedWidth(34)
        self._preview_page_lbl = QLabel("1 / 1")
        self._preview_page_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._next_btn = QPushButton(">")
        self._next_btn.setFixedWidth(34)
        self._prev_btn.clicked.connect(lambda: self._step_preview(-1))
        self._next_btn.clicked.connect(lambda: self._step_preview(1))
        nav_row.addStretch(1)
        nav_row.addWidget(self._prev_btn)
        nav_row.addWidget(self._preview_page_lbl)
        nav_row.addWidget(self._next_btn)
        nav_row.addStretch(1)
        right_l.addLayout(nav_row)

        root.addWidget(right, stretch=1)

        # Wire live preview updates
        self._rb_all.toggled.connect(self._on_range_changed)
        self._rb_current.toggled.connect(self._on_range_changed)
        self._rb_range.toggled.connect(self._on_range_changed)
        self._range_edit.textChanged.connect(self._on_range_changed)
        self._orient_combo.currentIndexChanged.connect(self._refresh_preview)
        self._scale_combo.currentIndexChanged.connect(self._refresh_preview)
        self._color_combo.currentIndexChanged.connect(self._refresh_preview)

    def _retranslate_ui(self) -> None:
        self.setWindowTitle(f"{self._t('print_title')} — {self._pdf_path.name}")
        self._general_grp.setTitle(self._t("print_title"))
        self._printer_lbl.setText(self._t("print_printer"))
        self._copies_lbl.setText(self._t("print_copies"))
        self._collate_cb.setText(self._t("print_collate"))

        self._pages_grp.setTitle(self._t("print_pages_group"))
        self._rb_all.setText(self._t("print_pages_all"))
        self._rb_current.setText(self._t("print_pages_current"))
        self._rb_range.setText(self._t("print_pages_range"))

        self._orient_lbl.setText(self._t("print_orientation"))
        self._orient_combo.clear()
        self._orient_combo.addItem(self._t("print_orient_auto"), "auto")
        self._orient_combo.addItem(self._t("print_orient_portrait"), "portrait")
        self._orient_combo.addItem(self._t("print_orient_landscape"), "landscape")

        self._scale_lbl.setText(self._t("print_scaling"))
        self._scale_combo.clear()
        self._scale_combo.addItem(self._t("print_scale_fit"), "fit")
        self._scale_combo.addItem(self._t("print_scale_actual"), "actual")
        self._scale_combo.addItem(self._t("print_scale_shrink"), "shrink")

        self._color_lbl.setText(self._t("print_color_mode"))
        self._color_combo.clear()
        self._color_combo.addItem(self._t("print_color"), "color")
        self._color_combo.addItem(self._t("print_grayscale"), "gray")

        self._preview_title_lbl.setText(self._t("print_preview_title"))
        self._print_btn.setText(self._t("print_run_btn"))
        self._sys_btn.setText(self._t("print_sys_dialog_btn"))

    def resolve_target_pages(self) -> list[int]:
        """Return 0-based page indices selected for printing."""
        if self._doc is None or self._doc.page_count == 0:
            return []
        total = self._doc.page_count
        if self._rb_current.isChecked():
            return [max(0, min(total - 1, self._current_page_index))]
        if self._rb_range.isChecked():
            spec = self._range_edit.text().strip()
            if not spec:
                return list(range(total))
            try:
                return parse_page_range(spec, total)
            except Exception:
                return []
        return list(range(total))

    def _on_range_changed(self, *_args: object) -> None:
        self._preview_pos = 0
        self._refresh_preview()

    def _step_preview(self, delta: int) -> None:
        pages = self.resolve_target_pages()
        if not pages:
            return
        self._preview_pos = max(0, min(len(pages) - 1, self._preview_pos + delta))
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        if self._doc is None or self._doc.page_count == 0:
            return
        pages = self.resolve_target_pages()
        if not pages:
            self._preview_page_lbl.setText("0 / 0")
            self._preview_stage.clear()
            self._prev_btn.setEnabled(False)
            self._next_btn.setEnabled(False)
            return

        self._preview_pos = max(0, min(len(pages) - 1, self._preview_pos))
        page_idx = pages[self._preview_pos]
        self._preview_page_lbl.setText(f"{self._preview_pos + 1} / {len(pages)}")
        self._prev_btn.setEnabled(self._preview_pos > 0)
        self._next_btn.setEnabled(self._preview_pos < len(pages) - 1)

        page = self._doc[page_idx]
        grayscale = self._color_combo.currentData() == "gray"
        pix = page.get_pixmap(
            dpi=96,
            colorspace=pymupdf.csGRAY if grayscale else pymupdf.csRGB,
            alpha=False,
            annots=True,
        )
        fmt = QImage.Format.Format_Grayscale8 if grayscale else QImage.Format.Format_RGB888
        page_img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()

        orient = self._orient_combo.currentData()
        stage_w = max(240, self._preview_stage.width() - 28)
        stage_h = max(280, self._preview_stage.height() - 28)
        is_landscape = (
            orient == "landscape"
            or (orient == "auto" and page.rect.width > page.rect.height)
        )
        sheet_ratio = (1.4142 if is_landscape else (1.0 / 1.4142))
        if stage_w / stage_h > sheet_ratio:
            sheet_h = stage_h
            sheet_w = int(sheet_h * sheet_ratio)
        else:
            sheet_w = stage_w
            sheet_h = int(sheet_w / sheet_ratio)

        sheet = QPixmap(max(10, sheet_w), max(10, sheet_h))
        sheet.fill(Qt.GlobalColor.white)
        painter = QPainter(sheet)
        margin = 10
        target_box = QRectF(
            margin, margin, max(1, sheet_w - 2 * margin), max(1, sheet_h - 2 * margin)
        )
        img_ratio = page_img.width() / max(1.0, float(page_img.height()))
        if target_box.width() / target_box.height() > img_ratio:
            draw_h = target_box.height()
            draw_w = draw_h * img_ratio
        else:
            draw_w = target_box.width()
            draw_h = draw_w / img_ratio
        dx = target_box.x() + (target_box.width() - draw_w) * 0.5
        dy = target_box.y() + (target_box.height() - draw_h) * 0.5
        painter.drawImage(QRectF(dx, dy, draw_w, draw_h), page_img)
        painter.end()
        self._preview_stage.setPixmap(sheet)

    def _configure_printer(self, printer: QPrinter) -> None:
        printer.setCopyCount(self._copies_spin.value())
        printer.setCollateCopies(self._collate_cb.isChecked())
        orient = self._orient_combo.currentData()
        if orient == "landscape":
            printer.setPageOrientation(QPageLayout.Orientation.Landscape)
        elif orient == "portrait":
            printer.setPageOrientation(QPageLayout.Orientation.Portrait)
        if self._color_combo.currentData() == "gray":
            printer.setColorMode(QPrinter.ColorMode.GrayScale)
        else:
            printer.setColorMode(QPrinter.ColorMode.Color)

    def print_to_printer(self, printer: QPrinter) -> int:
        """Render resolved target PDF pages onto ``printer`` and return printed page count."""
        if self._doc is None:
            return 0
        pages = self.resolve_target_pages()
        if not pages:
            return 0
        grayscale = self._color_combo.currentData() == "gray"
        scale_mode = self._scale_combo.currentData()
        painter = QPainter()
        if not painter.begin(printer):
            raise RuntimeError("Could not start print job on selected printer.")
        try:
            for out_idx, page_idx in enumerate(pages):
                if out_idx > 0:
                    printer.newPage()
                page = self._doc[page_idx]
                pix = page.get_pixmap(
                    dpi=300,
                    colorspace=pymupdf.csGRAY if grayscale else pymupdf.csRGB,
                    alpha=False,
                    annots=True,
                )
                fmt = QImage.Format.Format_Grayscale8 if grayscale else QImage.Format.Format_RGB888
                qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
                vp = painter.viewport()
                if scale_mode == "actual":
                    # Approximate 300 dpi -> printer dpi
                    res_x = max(72.0, float(printer.resolution()))
                    w = qimg.width() * (res_x / 300.0)
                    h = qimg.height() * (res_x / 300.0)
                    painter.drawImage(QRectF(0.0, 0.0, w, h), qimg)
                elif scale_mode == "shrink" and (
                    qimg.width() <= vp.width() and qimg.height() <= vp.height()
                ):
                    painter.drawImage(QRectF(0.0, 0.0, qimg.width(), qimg.height()), qimg)
                else:
                    ratio = min(
                        vp.width() / max(1.0, float(qimg.width())),
                        vp.height() / max(1.0, float(qimg.height())),
                    )
                    dw = qimg.width() * ratio
                    dh = qimg.height() * ratio
                    dx = (vp.width() - dw) * 0.5
                    dy = (vp.height() - dh) * 0.5
                    painter.drawImage(QRectF(dx, dy, dw, dh), qimg)
        finally:
            painter.end()
        return len(pages)

    def _on_print_clicked(self) -> None:
        printer_name = self._printer_combo.currentData()
        if not printer_name:
            QMessageBox.warning(self, self._t("print_title"), self._t("print_no_printers"))
            return
        printer = QPrinter(QPrinterInfo.printerInfo(str(printer_name)))
        self._configure_printer(printer)
        try:
            count = self.print_to_printer(printer)
            QMessageBox.information(
                self, self._t("print_title"), self._t("print_success").format(pages=count)
            )
            self.accept()
        except Exception as exc:
            QMessageBox.critical(
                self, self._t("print_title"), self._t("print_failed").format(error=str(exc))
            )

    def _on_system_dialog_clicked(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._configure_printer(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                count = self.print_to_printer(printer)
                QMessageBox.information(
                    self, self._t("print_title"), self._t("print_success").format(pages=count)
                )
                self.accept()
            except Exception as exc:
                QMessageBox.critical(
                    self, self._t("print_title"), self._t("print_failed").format(error=str(exc))
                )

    def close_document(self) -> None:
        if self._doc is not None:
            try:
                self._doc.close()
            finally:
                self._doc = None

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._refresh_preview()

    def done(self, result: int) -> None:
        self.close_document()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self.close_document()
        super().closeEvent(event)
