"""Page thumbnail sidebar with quick non-destructive page action triggers."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pymupdf
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.ui.i18n import DEFAULT_LANGUAGE, tr
from pedro_editor.ui.viewer.tile_cache import DEFAULT_THUMBNAIL_MAX_DIM, PdfTileCache

if TYPE_CHECKING:
    from pedro_editor.ui.viewer.document_session import DocumentSession


class ThumbnailSidebar(QWidget):
    """Left sidebar showing rendered PDF page thumbnails and quick-edit action buttons."""

    page_selected = Signal(int)
    rotate_requested = Signal(int, int)
    move_requested = Signal(int, int)
    delete_requested = Signal(int)
    close_requested = Signal()

    def __init__(
        self,
        lang: str = DEFAULT_LANGUAGE,
        *,
        show_header: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._lang = lang
        self._page_count = 0
        self.setMinimumWidth(0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        self._header_widget = QWidget()
        header = QHBoxLayout(self._header_widget)
        header.setContentsMargins(2, 0, 0, 0)
        header.setSpacing(4)
        self._title_label = QLabel()
        font = self._title_label.font()
        font.setBold(True)
        self._title_label.setFont(font)
        header.addWidget(self._title_label, stretch=1)

        self._close_btn = QToolButton()
        self._close_btn.setText("×")
        self._close_btn.setProperty("compactIcon", True)
        self._close_btn.setAutoRaise(True)
        self._close_btn.setFixedSize(24, 24)
        self._close_btn.clicked.connect(self.close_requested.emit)
        header.addWidget(self._close_btn)
        self._header_widget.setVisible(show_header)
        layout.addWidget(self._header_widget)

        self._body_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(6)

        self._list = QListWidget()
        self._list.setViewMode(QListView.ViewMode.IconMode)
        self._list.setFlow(QListView.Flow.TopToBottom)
        self._list.setWrapping(False)
        self._list.setResizeMode(QListView.ResizeMode.Adjust)
        self._list.setMovement(QListView.Movement.Static)
        self._list.setUniformItemSizes(True)
        self._list.setIconSize(QSize(124, 124))
        self._list.setGridSize(QSize(148, 152))
        self._list.setSpacing(4)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.currentRowChanged.connect(self._on_row_changed)
        self._body_layout.addWidget(self._list, stretch=1)

        self._btn_container = QWidget()
        btn_grid = QGridLayout(self._btn_container)
        btn_grid.setContentsMargins(0, 0, 0, 0)
        btn_grid.setSpacing(4)
        self._rotate_btn = QPushButton()
        self._move_up_btn = QPushButton()
        self._move_down_btn = QPushButton()
        self._delete_btn = QPushButton()

        self._rotate_btn.clicked.connect(self._on_rotate_clicked)
        self._move_up_btn.clicked.connect(self._on_move_up_clicked)
        self._move_down_btn.clicked.connect(self._on_move_down_clicked)
        self._delete_btn.clicked.connect(self._on_delete_clicked)

        btn_grid.addWidget(self._rotate_btn, 0, 0)
        btn_grid.addWidget(self._delete_btn, 0, 1)
        btn_grid.addWidget(self._move_up_btn, 1, 0)
        btn_grid.addWidget(self._move_down_btn, 1, 1)
        self._body_layout.addWidget(self._btn_container)
        layout.addLayout(self._body_layout, stretch=1)

        self.retranslate_ui(lang)
        self._update_button_states()

    def populate_session(
        self,
        session: DocumentSession,
        cache: PdfTileCache,
        *,
        max_dim: int = DEFAULT_THUMBNAIL_MAX_DIM,
        selected_index: int = 0,
    ) -> None:
        """Populate thumbnail list from an in-memory :class:`DocumentSession`."""
        self._list.blockSignals(True)
        self._list.clear()
        self._page_count = session.page_count
        doc_key = f"{session.path}::r{session.revision}"
        for idx in range(session.page_count):
            page = session.get_pymupdf_page(idx)
            thumb_img = cache.get_thumbnail(page, doc_key, idx, max_dim=max_dim)
            pixmap = QPixmap.fromImage(thumb_img)
            item = QListWidgetItem(QIcon(pixmap), str(idx + 1))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
            self._list.addItem(item)
        if session.page_count > 0:
            clamped = max(0, min(session.page_count - 1, selected_index))
            self._list.setCurrentRow(clamped)
        self._list.blockSignals(False)
        self._update_button_states()

    def populate(
        self,
        doc: pymupdf.Document,
        doc_key: str,
        cache: PdfTileCache,
        *,
        max_dim: int = DEFAULT_THUMBNAIL_MAX_DIM,
    ) -> None:
        """Populate thumbnail list from ``doc`` using ``cache``."""
        self._list.blockSignals(True)
        self._list.clear()
        self._page_count = doc.page_count
        for idx in range(doc.page_count):
            thumb_img = cache.get_thumbnail(doc[idx], doc_key, idx, max_dim=max_dim)
            pixmap = QPixmap.fromImage(thumb_img)
            item = QListWidgetItem(QIcon(pixmap), str(idx + 1))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
            self._list.addItem(item)
        if doc.page_count > 0:
            self._list.setCurrentRow(0)
        self._list.blockSignals(False)
        self._update_button_states()

    def select_page(self, page_index_0based: int) -> None:
        """Select the thumbnail matching ``page_index_0based`` without re-emitting signals."""
        if 0 <= page_index_0based < self._list.count():
            self._list.blockSignals(True)
            self._list.setCurrentRow(page_index_0based)
            item = self._list.item(page_index_0based)
            if item is not None:
                self._list.scrollToItem(item)
            self._list.blockSignals(False)
            self._update_button_states()

    def set_horizontal_mode(self, horizontal: bool) -> None:
        """Switch thumbnail strip layout between horizontal (top/bottom) and vertical."""
        self.setMinimumHeight(0)
        self.setMaximumHeight(16_777_215)
        if horizontal:
            self._body_layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._list.setFlow(QListView.Flow.LeftToRight)
            self._list.setIconSize(QSize(100, 100))
            self._list.setGridSize(QSize(120, 128))
            self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        else:
            self._body_layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self._list.setFlow(QListView.Flow.TopToBottom)
            self._list.setIconSize(QSize(124, 124))
            self._list.setGridSize(QSize(148, 152))
            self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def clear(self) -> None:
        """Remove all thumbnails and disable page action buttons."""
        self._list.blockSignals(True)
        self._list.clear()
        self._page_count = 0
        self._list.blockSignals(False)
        self._update_button_states()

    def retranslate_ui(self, lang: str) -> None:
        """Update sidebar labels and button captions for ``lang``."""
        self._lang = lang
        self._title_label.setText(tr("viewer_pages_title", lang))
        self._close_btn.setToolTip(tr("viewer_close_panel", lang))
        self._rotate_btn.setText(tr("viewer_thumb_rotate", lang))
        self._move_up_btn.setText(tr("viewer_thumb_up", lang))
        self._move_down_btn.setText(tr("viewer_thumb_down", lang))
        self._delete_btn.setText(tr("viewer_thumb_delete", lang))

    def _selected_page_1based(self) -> int | None:
        row = self._list.currentRow()
        if row < 0 or row >= self._page_count:
            return None
        return row + 1

    def _update_button_states(self) -> None:
        row = self._list.currentRow()
        has_page = 0 <= row < self._page_count
        self._rotate_btn.setEnabled(has_page)
        self._move_up_btn.setEnabled(has_page and row > 0)
        self._move_down_btn.setEnabled(has_page and row < self._page_count - 1)
        self._delete_btn.setEnabled(has_page and self._page_count > 1)

    def _on_row_changed(self, row: int) -> None:
        self._update_button_states()
        if 0 <= row < self._page_count:
            self.page_selected.emit(row)

    def _on_rotate_clicked(self) -> None:
        page_num = self._selected_page_1based()
        if page_num is not None:
            self.rotate_requested.emit(page_num, 90)

    def _on_move_up_clicked(self) -> None:
        page_num = self._selected_page_1based()
        if page_num is not None and page_num > 1:
            self.move_requested.emit(page_num, -1)

    def _on_move_down_clicked(self) -> None:
        page_num = self._selected_page_1based()
        if page_num is not None and page_num < self._page_count:
            self.move_requested.emit(page_num, 1)

    def _on_delete_clicked(self) -> None:
        page_num = self._selected_page_1based()
        if page_num is not None and self._page_count > 1:
            self.delete_requested.emit(page_num)
