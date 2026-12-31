"""UI tests for v0.3.0-m12: sub-pixel zoom, click-to-scroll, Stamp Studio, and polish."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pedro_editor.core.custom_stamps import CustomStampLibrary
from pedro_editor.core.stamps import StampKind, StampPlacement, StampPreset, StampSpec
from pedro_editor.ui.app import MainWindow
from pedro_editor.ui.theme import FocusOnlyWheelFilter
from pedro_editor.ui.viewer.canvas import TiledPageItem
from pedro_editor.ui.viewer.pdf_renderer import AsyncPdfViewportRenderer, ViewportRenderRequest
from pedro_editor.ui.viewer.stamp_manager_dialog import StampManagerDialog
from tests.fixtures.pdf_factory import create_large_format_a0_pdf


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])


def _wheel_event(pos: QPointF, delta_y: int = 120) -> QWheelEvent:
    return QWheelEvent(
        pos,
        pos,
        QPoint(0, 0),
        QPoint(0, delta_y),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def test_focus_only_wheel_filter_blocks_unfocused_value_controls(qapp: QApplication) -> None:
    _ = qapp
    flt = FocusOnlyWheelFilter()
    area = QScrollArea()
    body = QWidget()
    lay = QVBoxLayout(body)
    spin = QSpinBox()
    spin.setRange(0, 100)
    spin.setValue(42)
    dspin = QDoubleSpinBox()
    dspin.setRange(0.0, 100.0)
    dspin.setValue(3.5)
    combo = QComboBox()
    combo.addItems(["A", "B", "C"])
    combo.setCurrentIndex(1)
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(50)
    for w in (spin, dspin, combo, slider):
        lay.addWidget(w)
    area.setWidget(body)
    area.show()

    # Unfocused: wheel MUST be blocked and StrongFocus enforced
    for w in (spin, dspin, combo, slider):
        assert flt.eventFilter(w, _wheel_event(QPointF(5, 5), 120)) is True
        assert w.focusPolicy() == Qt.FocusPolicy.StrongFocus
    # Inner QLineEdit of unfocused QDoubleSpinBox must also be blocked
    le = dspin.lineEdit()
    assert le is not None
    assert flt.eventFilter(le, _wheel_event(QPointF(5, 5), 120)) is True

    assert spin.value() == 42
    assert dspin.value() == 3.5
    assert combo.currentIndex() == 1
    assert slider.value() == 50

    # Once explicitly focused: filter allows wheel event through
    spin.setFocus()
    qapp.processEvents()
    assert flt.eventFilter(spin, _wheel_event(QPointF(5, 5), 120)) is False
    area.close()


def test_subpixel_zoom_zero_anchor_drift_rgb32_and_deferred_hd_swap(
    qapp: QApplication, tmp_path: Path
) -> None:
    pdf_path = create_large_format_a0_pdf(tmp_path / "subpix.pdf")
    win = MainWindow()
    try:
        win.resize(1200, 780)
        win.show()
        qapp.processEvents()
        win._viewer_tab.open_document(pdf_path)
        qapp.processEvents()
        canvas = win._viewer_tab._canvas
        page_item = canvas.page_item
        assert isinstance(page_item, TiledPageItem)

        # Overscroll margin eliminates clamp jumps near fit-page
        assert canvas.sceneRect().left() <= -180.0

        canvas.set_zoom(0.5)
        canvas.centerOn(page_item.boundingRect().center())
        qapp.processEvents()
        vp_pos = QPointF(canvas.viewport().width() * 0.42, canvas.viewport().height() * 0.38)
        inv0, ok0 = canvas.viewportTransform().inverted()
        assert ok0
        anchor_scene = inv0.map(vp_pos)

        for z in (0.28, 0.53, 1.17, 2.63, 6.1, 14.4):
            canvas.zoom_at(z, vp_pos, interactive=True, anchor_scene=anchor_scene)
            err = canvas.viewportTransform().map(anchor_scene) - vp_pos
            assert abs(err.x()) < 0.01 and abs(err.y()) < 0.01, f"Subpixel drift at z={z}: {err}"

        # Deferred HD swap holds mid-flight image and flushes cleanly on settle
        page_item._applied_generation = 0
        page_item._generation = 2
        img = QImage(200, 150, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        page_item._promote_hd(1, 1.0, QRectF(0, 0, 200, 150), img)
        page_item.set_interactive_zooming(True)
        img2 = QImage(220, 160, QImage.Format.Format_RGB32)
        img2.fill(Qt.GlobalColor.lightGray)
        page_item.apply_hd_viewport(2, page_item._doc_key, 0, 2.0, QRectF(0, 0, 220, 160), img2)
        assert page_item._deferred_hd is not None
        assert page_item._hd_zoom == 1.0
        assert page_item.flush_deferred_hd() is True
        assert page_item._hd_zoom == 2.0

        # Background renderer returns Format_RGB32 for fast opaque raster blits
        renderer = AsyncPdfViewportRenderer()
        try:
            res = renderer._worker._render_one(
                ViewportRenderRequest(
                    generation=1,
                    doc_key="rgb32_chk",
                    pdf_bytes=pdf_path.read_bytes(),
                    doc_path=None,
                    source_page_index=0,
                    rotation_delta=0,
                    page_width_pt=float(page_item.boundingRect().width()),
                    page_height_pt=float(page_item.boundingRect().height()),
                    zoom=1.0,
                    dpr=1.0,
                    clip_scene_rect=QRectF(0.0, 0.0, 200.0, 200.0),
                )
            )
            assert res is not None
            assert res[1].format() == QImage.Format.Format_RGB32
        finally:
            renderer.shutdown()
    finally:
        win._viewer_tab.close_all_documents()
        win.close()


def test_stamp_manager_dialog_and_placed_stamp_recolor(
    qapp: QApplication, tmp_path: Path
) -> None:
    _ = qapp
    lib = CustomStampLibrary(storage_dir=tmp_path / "stamp_lib")
    dlg = StampManagerDialog(lib, "pl")
    try:
        assert dlg._preset_list.count() == len(StampPreset)
        dlg._txt_name_edit.setText("Moja Pieczątka")
        dlg._txt_title_edit.setText("OK")
        saved = dlg._save_text_stamp()
        assert saved is not None
        assert dlg._custom_list.count() == 1
        assert lib.get_stamp("Moja Pieczątka") is not None
    finally:
        dlg.close()

    # Placed stamp Recolor & Replace Color update StampSpec live
    pdf_path = create_large_format_a0_pdf(tmp_path / "st_edit.pdf")
    win = MainWindow()
    try:
        win._viewer_tab.open_document(pdf_path)
        vt = win._viewer_tab
        uid = vt.add_stamp(
            StampSpec(
                kind=StampKind.PRESET,
                preset=StampPreset.APPROVED,
                placement=StampPlacement(page_number=1, x=100.0, y=100.0, width=180.0, height=72.0),
            )
        )
        vt._canvas.select_overlays([("stamp", uid)])
        qapp.processEvents()
        vt._stamp_recolor_cb.setChecked(True)
        vt._stamp_replace_cb.setChecked(True)
        vt._stamp_replace_tol_spin.setValue(35)
        entry = vt._session.get_stamp(uid)
        assert entry is not None
        assert entry.spec.recolor is not None
        assert entry.spec.replace_from_color is not None
        assert entry.spec.replace_to_color is not None
        assert abs(entry.spec.replace_tolerance - 0.35) < 1e-6
    finally:
        vt.close_all_documents()
        win.close()
