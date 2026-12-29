"""100% offline inline vector SVG icon pack rendered with QtSvg."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVG_HEADER = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round">'
)
_SVG_FOOTER = "</svg>"

_ICON_PATHS: dict[str, str] = {
    "viewer": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
    '<path d="M14 2v6h6"/><path d="M9 15l2 2 4-4"/>',
    "compress": '<path d="M4 14h6v6"/><path d="M20 10h-6V4"/>'
    '<path d="M14 10l7-7"/><path d="M3 21l7-7"/>',
    "convert": '<path d="M16 3h5v5"/><path d="M4 20L21 3"/>'
    '<path d="M21 16v5h-5"/><path d="M15 15l6 6"/><path d="M4 4l5 5"/>',
    "pages": '<rect x="8" y="2" width="12" height="16" rx="2"/>'
    '<path d="M4 6v14a2 2 0 0 0 2 2h10"/>',
    "split_merge": '<path d="M8 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3"/>'
    '<path d="M16 3h3a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-3"/>'
    '<path d="M12 4v16"/>',
    "rotate": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "reorder": '<path d="M3 6h18"/><path d="M3 12h18"/><path d="M3 18h18"/>'
    '<path d="M7 3v6"/><path d="M17 15v6"/>',
    "flatten": '<path d="M12 3l9 5-9 5-9-5 9-5z"/>'
    '<path d="M3 13l9 5 9-5"/><path d="M3 17l9 5 9-5"/>',
    "watermark": '<path d="M12 2l3 7h7l-5.5 4.5L18 21l-6-4-6 4 1.5-7.5L2 9h7z"/>',
    "open": '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "recent": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
    '<path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>',
    "redo": '<path d="M15 14l5-5-5-5"/><path d="M20 9H9a5 5 0 0 0 0 10h3"/>',
    "paste": '<rect x="8" y="2" width="8" height="4" rx="1"/>'
    '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>',
    "duplicate": '<rect x="9" y="9" width="13" height="13" rx="2"/>'
    '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "send_to": '<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/>',
    "zoom_in": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>'
    '<path d="M11 8v6"/><path d="M8 11h6"/>',
    "zoom_out": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/><path d="M8 11h6"/>',
    "fit_width": '<path d="M4 12h16"/><path d="M8 8l-4 4 4 4"/><path d="M16 8l4 4-4 4"/>',
    "fit_page": '<path d="M4 9V4h5"/><path d="M20 9V4h-5"/>'
    '<path d="M4 15v5h5"/><path d="M20 15v5h-5"/>',
    "pages_panel": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    "props_panel": '<rect x="3" y="4" width="18" height="16" rx="2"/>'
    '<path d="M15 4v16"/><path d="M7 9h4"/><path d="M7 13h4"/>',
    "reset_layout": '<rect x="3" y="3" width="7" height="7" rx="1"/>'
    '<rect x="14" y="3" width="7" height="7" rx="1"/>'
    '<rect x="3" y="14" width="7" height="7" rx="1"/>'
    '<rect x="14" y="14" width="7" height="7" rx="1"/>',
    "grid": '<rect x="3" y="3" width="18" height="18" rx="1"/>'
    '<path d="M3 9h18"/><path d="M3 15h18"/><path d="M9 3v18"/><path d="M15 3v18"/>',
    "select": '<path d="M5 3l14 9-6 2-2 6L5 3z"/>',
    "pan": '<path d="M12 2v20"/><path d="M2 12h20"/>'
    '<path d="M8 6l4-4 4 4"/><path d="M8 18l4 4 4-4"/>'
    '<path d="M6 8l-4 4 4 4"/><path d="M18 8l4 4-4 4"/>',
    "calibrate": '<rect x="2" y="7" width="20" height="10" rx="1.5"/>'
    '<path d="M6 7v4"/><path d="M10 7v3"/><path d="M14 7v4"/><path d="M18 7v3"/>',
    "distance": '<path d="M3 12h18"/><path d="M3 8v8"/><path d="M21 8v8"/>',
    "polyline": '<path d="M4 18l6-10 5 6 5-9"/>'
    '<circle cx="4" cy="18" r="1.5"/><circle cx="10" cy="8" r="1.5"/>'
    '<circle cx="15" cy="14" r="1.5"/><circle cx="20" cy="5" r="1.5"/>',
    "area": '<polygon points="4,18 7,6 19,8 17,19"/>',
    "stamp": '<path d="M5 20h14"/><path d="M6 16h12v2H6z"/>'
    '<path d="M10 16v-3a2 2 0 1 1 4 0v3"/>'
    '<circle cx="12" cy="7" r="3"/>',
    "text": '<path d="M5 5h14"/><path d="M12 5v14"/><path d="M9 19h6"/>',
    "callout": '<path d="M4 5h16v10H9l-5 4V5z"/>',
    "arrow": '<path d="M5 19L19 5"/><path d="M11 5h8v8"/>',
    "highlight": '<path d="M15 4l5 5-9 9H6v-5l9-9z"/><path d="M4 20h16"/>',
    "note": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
    '<path d="M8 13h8"/><path d="M8 17h5"/>',
    "redact": '<rect x="3" y="5" width="18" height="14" rx="1"/>'
    '<path d="M5 17L19 7"/>',
    "theme": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    "shortcuts": '<rect x="2" y="5" width="20" height="14" rx="2"/>'
    '<path d="M6 10h.01"/><path d="M10 10h.01"/><path d="M14 10h.01"/>'
    '<path d="M18 10h.01"/><path d="M7 15h10"/>',
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
    ),
    "typewriter": '<path d="M4 6h16"/><path d="M12 6v13"/><path d="M8 19h8"/>',
    "underline": '<path d="M6 4v6a6 6 0 0 0 12 0V4"/><path d="M4 20h16"/>',
    "strikethrough": '<path d="M4 12h16"/>'
    '<path d="M16 7a4 4 0 0 0-8 0c0 2 2 3 4 3.5"/>'
    '<path d="M8 17a4 4 0 0 0 8 0c0-1.5-1-2.5-2.5-3"/>',
    "line": '<path d="M4 20L20 4"/>',
    "pencil": '<path d="M17 3l4 4L8 20H4v-4L17 3z"/>',
    "polyline_shape": '<path d="M4 18l5-10 6 8 5-10"/>',
    "polygon": '<polygon points="12,3 21,9 18,20 6,20 3,9"/>',
    "rect": '<rect x="3" y="6" width="18" height="12" rx="1"/>',
    "square": '<rect x="5" y="5" width="14" height="14" rx="1"/>',
    "ellipse": '<ellipse cx="12" cy="12" rx="9" ry="6"/>',
    "circle": '<circle cx="12" cy="12" r="8"/>',
    "cloud": '<path d="M7 18a4 4 0 0 1-.8-7.9A5.5 5.5 0 0 1 17 8.5'
    'a3.5 3.5 0 0 1 1 6.9c0 1.4-1.2 2.6-2.7 2.6H7z"/>',
    "custom_shape": '<polygon points="12,2 15,9 22,9 16.5,14 18.5,21 12,17 5.5,21 '
    '7.5,14 2,9 9,9"/>',
    "dim_shape": '<rect x="5" y="6" width="14" height="11" rx="1"/>'
    '<path d="M5 20h14"/><path d="M2 6v11"/>',
    "angle": '<path d="M4 19h16"/><path d="M4 19L15 6"/><path d="M10 19a6 6 0 0 0-2.5-4.8"/>',
    "home": '<path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/>',
    "comment_tab": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "measure_tab": '<rect x="2" y="7" width="20" height="10" rx="1.5"/>'
    '<path d="M6 7v4"/><path d="M10 7v3"/><path d="M14 7v4"/><path d="M18 7v3"/>',
    "processing_tab": '<path d="M12 2v4"/><path d="M12 18v4"/><path d="M4.9 4.9l2.8 2.8"/>'
    '<path d="M16.3 16.3l2.8 2.8"/><path d="M2 12h4"/><path d="M18 12h4"/>'
    '<circle cx="12" cy="12" r="4"/>',
    "pen": '<path d="M12 19l7-7 3 3-7 7-3-3z"/><path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18"/>'
    '<path d="M2 2l7.586 7.586"/>',
    "fineliner": '<path d="M4 20l4-1 11-11-3-3L5 16l-1 4z"/><path d="M14 7l3 3"/>'
    '<path d="M3 21h1"/>',
    "brush": '<path d="M18 3l3 3-8 8-3-3 8-8z"/>'
    '<path d="M10 14c-2 0-3 1.5-3 3 0 1.5-1.5 2-3 2 1.5 1.5 4 2 6 1s3-3 2-5l-2-1z"/>',
    "marker": '<path d="M4 20h4l11-11-4-4L4 16v4z"/><path d="M13 7l4 4"/>'
    '<path d="M4 20l-1 1h10"/>',
    "spray": '<rect x="8" y="8" width="8" height="13" rx="2"/><path d="M10 8V5h4v3"/>'
    '<circle cx="18" cy="4" r="0.8"/><circle cx="21" cy="6" r="0.8"/>'
    '<circle cx="19.5" cy="9" r="0.8"/><circle cx="22" cy="3" r="0.8"/>',
    "eraser": '<path d="M20 20H7L3 16a2 2 0 0 1 0-2.8L13.2 3a2 2 0 0 1 2.8 0L21 8'
    'a2 2 0 0 1 0 2.8L12.8 19"/>',
    "new_tab": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "select_all": '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 12l3 3 5-6"/>',
    "select_none": '<rect x="4" y="4" width="16" height="16" rx="2"/>',
    "invert_sel": '<rect x="4" y="4" width="16" height="16" rx="2"/>'
    '<path d="M4 20L20 4"/>',
}


@lru_cache(maxsize=128)
def _render_icon_pixmap(name: str, color: str, size: int) -> QPixmap:
    body = _ICON_PATHS.get(name, _ICON_PATHS["viewer"])
    svg = f"{_SVG_HEADER}{body}{_SVG_FOOTER}".replace("currentColor", color)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return pixmap


def get_icon(name: str, *, dark: bool = False, size: int = 18) -> QIcon:
    """Return a cached crisp vector SVG ``QIcon`` tinted for light or dark theme."""
    color = "#E6EAF2" if dark else "#1E293B"
    return QIcon(_render_icon_pixmap(name, color, max(12, size)))
