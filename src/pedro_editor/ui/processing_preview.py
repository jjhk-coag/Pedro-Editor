"""Unified visual PDF preview and multi-select thumbnail pane for PDF Processing tools."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pymupdf
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core.io_utils import open_pdf
from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.icons import get_icon
from pedro_editor.ui.viewer.tile_cache import PdfTileCache


def format_page_selection(pages_1based: Sequence[int]) -> str:
    """Format sorted unique 1-based page numbers into compact ranges (e.g. ``'1-3,5,7-8'``)."""
    unique = sorted({int(p) for p in pages_1based if int(p) >= 1})
    if not unique:
        return ""
    ranges: list[str] = []
    start = prev = unique[0]
    for p in unique[1:]:
        if p == prev + 1:
            prev = p
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = p
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def _extract_local_files(urls: list[object], suffixes: tuple[str, ...] = ()) -> list[Path]:
    found: list[Path] = []
    for url in urls:
        is_local = getattr(url, "isLocalFile", None)
        to_local = getattr(url, "toLocalFile", None)
        if callable(is_local) and callable(to_local) and is_local():
            candidate = Path(str(to_local()))
            if not suffixes or candidate.suffix.lower() in suffixes:
                found.append(candidate)
    return found


class DropLineEdit(QLineEdit):
    """QLineEdit accepting drag-and-drop of a single local file path."""

    file_dropped = Signal(Path)

    def __init__(
        self,
        suffixes: tuple[str, ...] = (".pdf",),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._suffixes = suffixes
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if _extract_local_files(event.mimeData().urls(), self._suffixes):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if _extract_local_files(event.mimeData().urls(), self._suffixes):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        files = _extract_local_files(event.mimeData().urls(), self._suffixes)
        if files:
            self.setText(str(files[0]))
            self.file_dropped.emit(files[0])
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class DropFileListWidget(QListWidget):
    """QListWidget accepting drag-and-drop of multiple local PDF or image files."""

    files_dropped = Signal(object)

    def __init__(
        self,
        suffixes: tuple[str, ...] = (".pdf",),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._suffixes = suffixes
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if _extract_local_files(event.mimeData().urls(), self._suffixes):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if _extract_local_files(event.mimeData().urls(), self._suffixes):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        files = _extract_local_files(event.mimeData().urls(), self._suffixes)
        if files:
            for p in files:
                self.addItem(str(p))
            self.files_dropped.emit(files)
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class PdfProcessingPreviewPane(QWidget):
    """Shared single-window document preview with checkable page thumbnails for batch tools."""

    pdf_loaded = Signal(Path)
    pdf_dropped = Signal(Path)
    files_dropped = Signal(object)
    pages_selection_changed = Signal(str)

    def __init__(self, lang: str = DEFAULT_LANGUAGE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lang = lang if lang in ("pl", "en") else DEFAULT_LANGUAGE
        self._dark = False
        self._doc: pymupdf.Document | None = None
        self._path: Path | None = None
        self._cache = PdfTileCache()
        self._current_preview_idx = 0
        self._syncing_checks = False
        self.setAcceptDrops(True)
        self.setMinimumSize(0, 0)
        self._build_ui()
        self.retranslate_ui(self._lang)

    def _t(self, key: str) -> str:
        return tr(key, self._lang)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left column: checkable thumbnails + All/None/Invert buttons
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)

        self._thumbs_lbl = QLabel()
        left_layout.addWidget(self._thumbs_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(2)
        self._sel_all_btn = QToolButton()
        self._sel_none_btn = QToolButton()
        self._sel_inv_btn = QToolButton()
        for b in (self._sel_all_btn, self._sel_none_btn, self._sel_inv_btn):
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        left_layout.addLayout(btn_row)

        self._thumbs_list = QListWidget()
        self._thumbs_list.setViewMode(QListView.ViewMode.IconMode)
        self._thumbs_list.setFlow(QListView.Flow.TopToBottom)
        self._thumbs_list.setWrapping(False)
        self._thumbs_list.setResizeMode(QListView.ResizeMode.Adjust)
        self._thumbs_list.setMovement(QListView.Movement.Static)
        self._thumbs_list.setUniformItemSizes(True)
        self._thumbs_list.setIconSize(QSize(96, 96))
        self._thumbs_list.setGridSize(QSize(130, 128))
        self._thumbs_list.setSpacing(3)
        self._thumbs_list.setMinimumWidth(140)
        left_layout.addWidget(self._thumbs_list, stretch=1)

        self._sel_summary_lbl = QLabel()
        self._sel_summary_lbl.setProperty("muted", True)
        self._sel_summary_lbl.setWordWrap(True)
        left_layout.addWidget(self._sel_summary_lbl)

        # Center column: general scaled page preview + file info
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        self._file_info_lbl = QLabel()
        self._file_info_lbl.setProperty("muted", True)
        right_layout.addWidget(self._file_info_lbl)

        self._preview_lbl = QLabel()
        self._preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_lbl.setMinimumSize(180, 140)
        right_layout.addWidget(self._preview_lbl, stretch=1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([160, 420])
        root.addWidget(splitter, stretch=1)

        self._thumbs_list.currentRowChanged.connect(self._on_preview_row_changed)
        self._thumbs_list.itemChanged.connect(self._on_item_check_changed)
        self._sel_all_btn.clicked.connect(lambda: self._bulk_check("all"))
        self._sel_none_btn.clicked.connect(lambda: self._bulk_check("none"))
        self._sel_inv_btn.clicked.connect(lambda: self._bulk_check("invert"))

    def apply_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._sel_all_btn.setIcon(get_icon("select_all", dark=self._dark, size=15))
        self._sel_none_btn.setIcon(get_icon("select_none", dark=self._dark, size=15))
        self._sel_inv_btn.setIcon(get_icon("invert_sel", dark=self._dark, size=15))

    def retranslate_ui(self, lang: str) -> None:
        self._lang = lang if lang in ("pl", "en") else "en"
        self._thumbs_lbl.setText(self._t("proc_thumbs_title"))
        self._sel_all_btn.setToolTip(self._t("proc_sel_all"))
        self._sel_none_btn.setToolTip(self._t("proc_sel_none"))
        self._sel_inv_btn.setToolTip(self._t("proc_sel_invert"))
        if self._doc is None:
            self._file_info_lbl.setText(self._t("proc_drop_hint"))
            self._preview_lbl.setText(self._t("proc_drop_hint"))
        self._update_selection_summary()

    @property
    def current_path(self) -> Path | None:
        return self._path

    def close_document(self) -> None:
        if self._doc is not None:
            try:
                self._doc.close()
            finally:
                self._doc = None
        self._path = None
        self._cache.clear()
        self._current_preview_idx = 0

    def clear(self) -> None:
        self.close_document()
        self._syncing_checks = True
        try:
            self._thumbs_list.clear()
        finally:
            self._syncing_checks = False
        self._preview_lbl.clear()
        self._preview_lbl.setText(self._t("proc_drop_hint"))
        self._file_info_lbl.setText(self._t("proc_drop_hint"))
        self._update_selection_summary()

    def load_pdf(self, path: Path | str) -> bool:
        target = Path(path)
        if not target.is_file():
            return False
        resolved = target.resolve()
        if self._path is not None and self._path == resolved and self._doc is not None:
            return True
        self.close_document()
        try:
            doc = open_pdf(resolved)
        except Exception:
            return False
        self._doc = doc
        self._path = resolved
        self._current_preview_idx = 0

        self._syncing_checks = True
        try:
            self._thumbs_list.clear()
            doc_key = f"proc::{resolved}"
            for idx in range(doc.page_count):
                thumb = self._cache.get_thumbnail(doc[idx], doc_key, idx, max_dim=110)
                item = QListWidgetItem(QIcon(QPixmap.fromImage(thumb)), str(idx + 1))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
                self._thumbs_list.addItem(item)
            if doc.page_count > 0:
                self._thumbs_list.setCurrentRow(0)
        finally:
            self._syncing_checks = False

        self._render_current_preview()
        self._update_selection_summary()
        self.pdf_loaded.emit(resolved)
        return True

    def selected_pages_1based(self) -> list[int]:
        pages: list[int] = []
        for idx in range(self._thumbs_list.count()):
            item = self._thumbs_list.item(idx)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                pages.append(idx + 1)
        return pages

    def set_selected_pages(self, pages_1based: Sequence[int]) -> None:
        target_set = set(pages_1based)
        self._syncing_checks = True
        try:
            for idx in range(self._thumbs_list.count()):
                item = self._thumbs_list.item(idx)
                if item is not None:
                    item.setCheckState(
                        Qt.CheckState.Checked
                        if (idx + 1) in target_set
                        else Qt.CheckState.Unchecked
                    )
        finally:
            self._syncing_checks = False
        self._update_selection_summary()

    def _bulk_check(self, mode: str) -> None:
        self._syncing_checks = True
        try:
            for idx in range(self._thumbs_list.count()):
                item = self._thumbs_list.item(idx)
                if item is None:
                    continue
                if mode == "all":
                    item.setCheckState(Qt.CheckState.Checked)
                elif mode == "none":
                    item.setCheckState(Qt.CheckState.Unchecked)
                else:
                    is_chk = item.checkState() == Qt.CheckState.Checked
                    item.setCheckState(
                        Qt.CheckState.Unchecked if is_chk else Qt.CheckState.Checked
                    )
        finally:
            self._syncing_checks = False
        self._emit_selection()

    def _on_item_check_changed(self, _item: QListWidgetItem) -> None:
        if self._syncing_checks:
            return
        self._emit_selection()

    def _emit_selection(self) -> None:
        spec = self._update_selection_summary()
        self.pages_selection_changed.emit(spec)

    def _update_selection_summary(self) -> str:
        spec = format_page_selection(self.selected_pages_1based())
        shown = spec if spec else "—"
        self._sel_summary_lbl.setText(self._t("proc_sel_summary").format(spec=shown))
        return spec

    def _on_preview_row_changed(self, row: int) -> None:
        if row < 0 or self._doc is None or row >= self._doc.page_count:
            return
        self._current_preview_idx = row
        self._render_current_preview()

    def _render_current_preview(self) -> None:
        if self._doc is None or self._doc.page_count == 0 or self._path is None:
            return
        idx = max(0, min(self._doc.page_count - 1, self._current_preview_idx))
        page = self._doc[idx]
        w_mm = page.rect.width * 25.4 / 72.0
        h_mm = page.rect.height * 25.4 / 72.0
        self._file_info_lbl.setText(
            f"{self._path.name} — {idx + 1}/{self._doc.page_count} ({w_mm:.0f} × {h_mm:.0f} mm)"
        )
        max_w = max(220, self._preview_lbl.width() - 12)
        max_h = max(220, self._preview_lbl.height() - 12)
        scale = min(
            max_w / max(1.0, float(page.rect.width)),
            max_h / max(1.0, float(page.rect.height)),
            2.0,
        )
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        qimg = QImage(
            pix.samples,
            pix.width,
            pix.height,
            pix.stride,
            QImage.Format.Format_RGB888,
        ).copy()
        self._preview_lbl.setPixmap(QPixmap.fromImage(qimg))

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        if self._doc is not None:
            self._render_current_preview()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if _extract_local_files(event.mimeData().urls(), (".pdf",)):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if _extract_local_files(event.mimeData().urls(), (".pdf",)):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        pdfs = _extract_local_files(event.mimeData().urls(), (".pdf",))
        if pdfs:
            self.load_pdf(pdfs[0])
            self.pdf_dropped.emit(pdfs[0])
            self.files_dropped.emit(pdfs)
            event.acceptProposedAction()
            return
        super().dropEvent(event)
