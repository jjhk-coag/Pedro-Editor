"""100% offline 3-color semantic vector SVG icon pack rendered with QtSvg."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVG_HEADER = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="{ink}" stroke-width="1.75" '
    'stroke-linecap="round" stroke-linejoin="round">'
)
_SVG_FOOTER = "</svg>"

# Category palettes: (accent_light, tint_light, accent_dark, tint_dark)
# Muted Office / PDF-XChange / CAD tones (non-neon).
_PALETTES: dict[str, tuple[str, str, str, str]] = {
    "file": ("#9A5B13", "#F6EBD8", "#D49B4B", "#3A2C18"),
    "view": ("#1E528E", "#E1ECF7", "#6CA0DC", "#1C2E45"),
    "comment": ("#A6631B", "#F7EBD9", "#D9A05B", "#3B2B17"),
    "measure": ("#1B6B4F", "#DFEFE8", "#5BA88A", "#173329"),
    "brush": ("#5B438C", "#EAE5F5", "#9B86C4", "#29213B"),
    "danger": ("#A82C2C", "#F6E2E2", "#D46A6A", "#3D1D1D"),
    "native": ("#1D6B7A", "#DFEFF2", "#5EA8B8", "#173138"),
    "neutral": ("#3B4758", "#E6EBF0", "#9AA6B5", "#2B3442"),
}

_ICON_CATEGORY: dict[str, str] = {
    "open": "file",
    "recent": "file",
    "save": "view",
    "save_as": "view",
    "print": "view",
    "trash": "danger",
    "new_doc": "file",
    "folder": "file",
    "file_menu": "danger",
    "process_save_as": "brush",
    "close_doc": "danger",
    "close_all": "danger",
    "doc_props": "view",
    "preferences": "neutral",
    "back_arrow": "neutral",
    "viewer": "view",
    "compress": "measure",
    "convert": "view",
    "pages": "file",
    "split_merge": "brush",
    "rotate": "measure",
    "rotate_left": "view",
    "rotate_right": "view",
    "reorder": "neutral",
    "flatten": "danger",
    "flatten_item": "danger",
    "watermark": "comment",
    "undo": "view",
    "redo": "view",
    "copy": "neutral",
    "paste": "file",
    "duplicate": "view",
    "send_to": "measure",
    "zoom_in": "view",
    "zoom_out": "view",
    "zoom_100": "view",
    "fit_width": "view",
    "fit_page": "view",
    "pages_panel": "file",
    "props_panel": "view",
    "objects_list": "measure",
    "underline_color": "danger",
    "swap_colors": "neutral",
    "bookmarks_panel": "comment",
    "status_bar": "neutral",
    "fullscreen": "view",
    "reset_layout": "neutral",
    "grid": "measure",
    "select": "view",
    "pan": "comment",
    "calibrate": "measure",
    "distance": "measure",
    "polyline": "measure",
    "area": "measure",
    "angle": "measure",
    "stamp": "measure",
    "text": "comment",
    "typewriter": "view",
    "callout": "comment",
    "arrow": "danger",
    "highlight": "comment",
    "underline": "view",
    "strikethrough": "danger",
    "line": "danger",
    "note": "comment",
    "redact": "danger",
    "pencil": "brush",
    "pen": "view",
    "fineliner": "neutral",
    "brush": "danger",
    "crayon": "brush",
    "watercolor": "view",
    "marker": "comment",
    "spray": "brush",
    "eraser": "danger",
    "polyline_shape": "view",
    "polygon": "view",
    "rect": "danger",
    "square": "danger",
    "ellipse": "view",
    "circle": "view",
    "cloud": "danger",
    "custom_shape": "comment",
    "dim_shape": "measure",
    "native_text": "native",
    "native_objects": "native",
    "home": "danger",
    "view_tab": "view",
    "comment_tab": "comment",
    "measure_tab": "measure",
    "processing_tab": "brush",
    "theme": "brush",
    "shortcuts": "neutral",
    "new_tab": "measure",
    "select_all": "measure",
    "select_none": "neutral",
    "invert_sel": "view",
    "first_page": "neutral",
    "prev_page": "neutral",
    "next_page": "neutral",
    "last_page": "neutral",
    "dock_float": "neutral",
    "dock_close": "neutral",
}

_ICON_PATHS: dict[str, str] = {
    "viewer": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" fill="{tint}"/>'
        '<path d="M14 2v6h6"/><path d="M9 15l2 2 4-4" stroke="{accent}" stroke-width="2.1"/>'
    ),
    "compress": (
        '<rect x="3" y="3" width="18" height="18" rx="3" fill="{tint}" stroke="{accent}"/>'
        '<path d="M4 14h6v6"/><path d="M20 10h-6V4"/>'
        '<path d="M14 10l6-6" stroke="{accent}"/><path d="M4 20l6-6" stroke="{accent}"/>'
    ),
    "convert": (
        '<rect x="3" y="5" width="11" height="14" rx="1.5" fill="{tint}"/>'
        '<path d="M16 4h5v5" stroke="{accent}"/><path d="M11 14L21 4" stroke="{accent}"/>'
        '<path d="M21 15v5h-5" stroke="{accent}"/><path d="M14 13l7 7"/>'
    ),
    "pages": (
        '<rect x="8" y="2" width="12" height="16" rx="2" fill="{tint}"/>'
        '<path d="M4 6v14a2 2 0 0 0 2 2h10" stroke="{accent}"/>'
    ),
    "split_merge": (
        '<rect x="3" y="4" width="7" height="16" rx="1" fill="{tint}"/>'
        '<rect x="14" y="4" width="7" height="16" rx="1" fill="{tint}"/>'
        '<path d="M12 2v20" stroke="{accent}" stroke-width="2"/>'
    ),
    "rotate": (
        '<circle cx="12" cy="12" r="8" fill="{tint}" stroke="none"/>'
        '<path d="M21 12a9 9 0 1 1-3-6.7L21 8" stroke="{accent}"/>'
        '<path d="M21 3v5h-5"/>'
    ),
    "rotate_left": (
        '<path d="M3 12a9 9 0 1 0 3-6.7L3 8" stroke="{accent}"/>'
        '<path d="M3 3v5h5"/><circle cx="12" cy="12" r="3" fill="{tint}"/>'
    ),
    "rotate_right": (
        '<path d="M21 12a9 9 0 1 1-3-6.7L21 8" stroke="{accent}"/>'
        '<path d="M21 3v5h-5"/><circle cx="12" cy="12" r="3" fill="{tint}"/>'
    ),
    "reorder": (
        '<path d="M3 6h18"/><path d="M3 12h18"/><path d="M3 18h18"/>'
        '<path d="M7 3v6" stroke="{accent}" stroke-width="2.1"/>'
        '<path d="M17 15v6" stroke="{accent}" stroke-width="2.1"/>'
    ),
    "flatten": (
        '<path d="M12 3l9 5-9 5-9-5 9-5z" fill="{tint}" stroke="{accent}"/>'
        '<path d="M3 13l9 5 9-5"/><path d="M3 17l9 5 9-5" stroke="{accent}"/>'
    ),
    "flatten_item": (
        '<rect x="4" y="4" width="16" height="12" rx="1.5" fill="{tint}"/>'
        '<path d="M12 7v8" stroke="{accent}" stroke-width="2"/>'
        '<path d="M8.5 11.5L12 15l3.5-3.5" stroke="{accent}" stroke-width="2"/>'
        '<path d="M4 20h16" stroke="{accent}" stroke-width="2.2"/>'
    ),
    "watermark": (
        '<path d="M12 2l3 7h7l-5.5 4.5L18 21l-6-4-6 4 1.5-7.5L2 9h7z" '
        'fill="{tint}" stroke="{accent}"/>'
    ),
    "open": (
        '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" '
        'fill="{tint}" stroke="{accent}"/>'
        '<path d="M3 10h18"/>'
    ),
    "recent": (
        '<circle cx="12" cy="12" r="9" fill="{tint}" stroke="{accent}"/>'
        '<path d="M12 7v5l3 2" stroke="{ink}"/>'
    ),
    "save": (
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" '
        'fill="{tint}" stroke="{accent}"/>'
        '<path d="M17 21v-7H7v7" fill="#FFFFFF"/><path d="M7 3v5h8"/>'
    ),
    "save_as": (
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z" fill="{tint}"/>'
        '<path d="M17 21v-6H7v6"/><path d="M7 3v5h8"/>'
        '<path d="M14 14l5-5 2 2-5 5H14v-2z" fill="{accent}" stroke="{accent}"/>'
    ),
    "new_doc": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" fill="{tint}"/>'
        '<path d="M14 2v6h6"/><path d="M12 11v6" stroke="{accent}" stroke-width="2"/>'
        '<path d="M9 14h6" stroke="{accent}" stroke-width="2"/>'
    ),
    "process_save_as": (
        '<circle cx="12" cy="12" r="8" fill="{tint}" stroke="{accent}"/>'
        '<path d="M12 8v8" stroke="{ink}"/><path d="M8.5 12.5L12 16l3.5-3.5" stroke="{accent}"/>'
    ),
    "close_doc": (
        '<rect x="4" y="4" width="16" height="16" rx="2" fill="{tint}"/>'
        '<path d="M9 9l6 6M15 9l-6 6" stroke="{accent}" stroke-width="2"/>'
    ),
    "close_all": (
        '<rect x="7" y="3" width="14" height="14" rx="2" fill="{tint}"/>'
        '<path d="M3 7v12a2 2 0 0 0 2 2h12"/>'
        '<path d="M11 7l6 6M17 7l-6 6" stroke="{accent}" stroke-width="1.9"/>'
    ),
    "doc_props": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" fill="{tint}"/>'
        '<path d="M14 2v6h6"/><path d="M12 11v5" stroke="{accent}" stroke-width="2"/>'
        '<circle cx="12" cy="8.5" r="0.8" fill="{accent}" stroke="{accent}"/>'
    ),
    "preferences": (
        '<circle cx="12" cy="12" r="3" fill="{tint}" stroke="{accent}"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06'
        'a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09'
        'A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06'
        'a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09'
        'A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06'
        'a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09'
        'a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06'
        'a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09'
        'a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "back_arrow": (
        '<circle cx="12" cy="12" r="9" fill="{tint}" stroke="none"/>'
        '<path d="M19 12H5"/><path d="M11 6l-6 6 6 6" stroke="{accent}" stroke-width="2"/>'
    ),
    "undo": (
        '<path d="M9 14L4 9l5-5" stroke="{accent}" stroke-width="2"/>'
        '<path d="M4 9h11a5 5 0 0 1 0 10h-3"/>'
    ),
    "redo": (
        '<path d="M15 14l5-5-5-5" stroke="{accent}" stroke-width="2"/>'
        '<path d="M20 9H9a5 5 0 0 0 0 10h3"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="12" height="12" rx="2" fill="{tint}"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "paste": (
        '<rect x="8" y="2" width="8" height="4" rx="1" fill="{accent}"/>'
        '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" '
        'fill="{tint}"/>'
    ),
    "duplicate": (
        '<rect x="9" y="9" width="12" height="12" rx="2" fill="{tint}" stroke="{accent}"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
        '<path d="M15 12v6M12 15h6" stroke="{accent}"/>'
    ),
    "send_to": (
        '<path d="M22 2L11 13" stroke="{accent}"/>'
        '<path d="M22 2l-7 20-4-9-9-4 20-7z" fill="{tint}" stroke="{accent}"/>'
    ),
    "zoom_in": (
        '<circle cx="11" cy="11" r="7" fill="{tint}"/>'
        '<path d="M21 21l-4.3-4.3"/>'
        '<path d="M11 8v6M8 11h6" stroke="{accent}" stroke-width="2"/>'
    ),
    "zoom_out": (
        '<circle cx="11" cy="11" r="7" fill="{tint}"/>'
        '<path d="M21 21l-4.3-4.3"/><path d="M8 11h6" stroke="{accent}" stroke-width="2"/>'
    ),
    "zoom_100": (
        '<rect x="3" y="5" width="18" height="14" rx="2" fill="{tint}"/>'
        '<path d="M7 9v6M11 9h2v6h-2zM16 9h2v6h-2z" stroke="{accent}" stroke-width="1.6"/>'
    ),
    "fit_width": (
        '<rect x="3" y="5" width="18" height="14" rx="1.5" fill="{tint}"/>'
        '<path d="M5 12h14" stroke="{accent}" stroke-width="1.9"/>'
        '<path d="M8 9l-3 3 3 3M16 9l3 3-3 3" stroke="{accent}"/>'
    ),
    "fit_page": (
        '<rect x="6" y="4" width="12" height="16" rx="1.5" fill="{tint}"/>'
        '<path d="M3 8V3h5M21 8V3h-5M3 16v5h5M21 16v5h-5" stroke="{accent}"/>'
    ),
    "pages_panel": (
        '<rect x="3" y="4" width="18" height="16" rx="2" fill="{tint}"/>'
        '<path d="M9 4v16" stroke="{accent}" stroke-width="2"/>'
        '<path d="M5.5 8h1.5M5.5 12h1.5M5.5 16h1.5"/>'
    ),
    "props_panel": (
        '<rect x="3" y="4" width="18" height="16" rx="2" fill="{tint}"/>'
        '<path d="M15 4v16" stroke="{accent}" stroke-width="2"/>'
        '<path d="M7 9h5M7 13h5M7 17h3"/>'
    ),
    "bookmarks_panel": (
        '<path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1z" '
        'fill="{tint}" stroke="{accent}"/>'
    ),
    "status_bar": (
        '<rect x="3" y="4" width="18" height="16" rx="2" fill="{tint}"/>'
        '<path d="M3 15h18" stroke="{accent}" stroke-width="2"/>'
    ),
    "fullscreen": (
        '<rect x="5" y="5" width="14" height="14" rx="1" fill="{tint}" stroke="none"/>'
        '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" stroke="{accent}" stroke-width="2"/>'
    ),
    "reset_layout": (
        '<rect x="3" y="3" width="7" height="7" rx="1" fill="{tint}"/>'
        '<rect x="14" y="3" width="7" height="7" rx="1" fill="{tint}"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1" fill="{tint}"/>'
        '<rect x="14" y="14" width="7" height="7" rx="1" stroke="{accent}"/>'
    ),
    "grid": (
        '<rect x="3" y="3" width="18" height="18" rx="1" fill="{tint}"/>'
        '<path d="M3 9h18M3 15h18M9 3v18M15 3v18" stroke="{accent}"/>'
    ),
    "select": (
        '<path d="M5 3l14 9-6 2-2 6L5 3z" fill="{tint}" stroke="{accent}" stroke-width="1.9"/>'
    ),
    "pan": (
        '<path d="M8.5 11.5V5.5a1.25 1.25 0 0 1 2.5 0v5.5'
        'M11 11V3.8a1.25 1.25 0 0 1 2.5 0V11'
        'M13.5 11V4.8a1.25 1.25 0 0 1 2.5 0V11.5'
        'M16 11.5V7.2a1.25 1.25 0 0 1 2.5 0v7.3'
        'c0 3.6-2.5 6.5-6.2 6.5-2.6 0-4.4-1.2-5.8-3.4l-2.3-3.6'
        'a1.35 1.35 0 0 1 2.15-1.6l2.15 2.4V11.5z" '
        'fill="{tint}" stroke="{ink}" stroke-width="1.6"/>'
    ),
    "print": (
        '<path d="M7 9V3h10v6" fill="{tint}"/>'
        '<rect x="3" y="9" width="18" height="8" rx="2" fill="{tint}" stroke="{accent}"/>'
        '<rect x="7" y="14" width="10" height="7" rx="1" fill="#FFFFFF" stroke="{ink}"/>'
        '<circle cx="17.5" cy="12" r="0.9" fill="{accent}" stroke="{accent}"/>'
    ),
    "trash": (
        '<path d="M3 6h18" stroke="{accent}" stroke-width="1.9"/>'
        '<path d="M8 6V4h8v2"/>'
        '<path d="M6 6l1 14a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-14" fill="{tint}"/>'
        '<path d="M10 11v6M14 11v6" stroke="{accent}"/>'
    ),
    "objects_list": (
        '<rect x="3" y="4" width="18" height="16" rx="2" fill="{tint}"/>'
        '<circle cx="7.5" cy="8.5" r="1.2" fill="{accent}" stroke="none"/>'
        '<path d="M11 8.5h7" stroke="{ink}"/>'
        '<circle cx="7.5" cy="12" r="1.2" fill="{accent}" stroke="none"/>'
        '<path d="M11 12h7" stroke="{ink}"/>'
        '<circle cx="7.5" cy="15.5" r="1.2" fill="{accent}" stroke="none"/>'
        '<path d="M11 15.5h5" stroke="{ink}"/>'
    ),
    "underline_color": (
        '<path d="M6 4v6a6 6 0 0 0 12 0V4" stroke="{ink}"/>'
        '<path d="M4 20h16" stroke="{accent}" stroke-width="2.8"/>'
    ),
    "swap_colors": (
        '<path d="M4 8h13l-3-3M20 16H7l3 3" stroke="{accent}" stroke-width="2"/>'
    ),
    "calibrate": (
        '<rect x="2" y="7" width="20" height="10" rx="1.5" fill="{tint}" stroke="{accent}"/>'
        '<path d="M6 7v4M10 7v3M14 7v4M18 7v3"/>'
    ),
    "distance": (
        '<path d="M3 12h18" stroke="{accent}" stroke-width="2.1"/>'
        '<path d="M3 8v8M21 8v8"/>'
        '<circle cx="3" cy="12" r="1.4" fill="{accent}"/>'
        '<circle cx="21" cy="12" r="1.4" fill="{accent}"/>'
    ),
    "polyline": (
        '<path d="M4 18l6-10 5 6 5-9" stroke="{accent}" stroke-width="1.9"/>'
        '<circle cx="4" cy="18" r="2" fill="{tint}"/>'
        '<circle cx="10" cy="8" r="2" fill="{tint}"/>'
        '<circle cx="15" cy="14" r="2" fill="{tint}"/>'
        '<circle cx="20" cy="5" r="2" fill="{tint}"/>'
    ),
    "area": (
        '<polygon points="4,18 7,6 19,8 17,19" fill="{tint}" stroke="{accent}" stroke-width="1.9"/>'
    ),
    "angle": (
        '<path d="M4 19h16M4 19L15 6" stroke="{accent}" stroke-width="2"/>'
        '<path d="M10 19a6 6 0 0 0-2.5-4.8" fill="{tint}"/>'
    ),
    "stamp": (
        '<path d="M5 20h14" stroke="{accent}" stroke-width="2"/>'
        '<path d="M6 16h12v2H6z" fill="{tint}"/>'
        '<path d="M10 16v-3a2 2 0 1 1 4 0v3" fill="{tint}"/>'
        '<circle cx="12" cy="7" r="3" fill="{tint}" stroke="{accent}"/>'
    ),
    "text": (
        '<rect x="3" y="4" width="18" height="16" rx="2" fill="{tint}"/>'
        '<path d="M7 8h10M12 8v8M9 16h6" stroke="{accent}" stroke-width="2"/>'
    ),
    "typewriter": (
        '<rect x="3" y="5" width="18" height="14" rx="1.5" fill="{tint}" stroke-dasharray="3 2"/>'
        '<path d="M7 9h10M12 9v7" stroke="{accent}" stroke-width="2"/>'
    ),
    "callout": (
        '<path d="M4 5h16v10H9l-5 4V5z" fill="{tint}" stroke="{accent}"/>'
        '<path d="M8 9h8M8 12h5"/>'
    ),
    "arrow": (
        '<path d="M5 19L19 5" stroke="{accent}" stroke-width="2.2"/>'
        '<path d="M11 5h8v8" stroke="{accent}" stroke-width="2"/>'
    ),
    "highlight": (
        '<path d="M15 4l5 5-9 9H6v-5l9-9z" fill="{tint}" stroke="{accent}"/>'
        '<path d="M4 20h16" stroke="{accent}" stroke-width="2.5"/>'
    ),
    "underline": (
        '<path d="M6 4v6a6 6 0 0 0 12 0V4"/>'
        '<path d="M4 20h16" stroke="{accent}" stroke-width="2.4"/>'
    ),
    "strikethrough": (
        '<path d="M16 7a4 4 0 0 0-8 0c0 2 2 3 4 3.5"/>'
        '<path d="M8 17a4 4 0 0 0 8 0c0-1.5-1-2.5-2.5-3"/>'
        '<path d="M4 12h16" stroke="{accent}" stroke-width="2.4"/>'
    ),
    "line": '<path d="M4 20L20 4" stroke="{accent}" stroke-width="2.2"/>',
    "note": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" '
        'fill="{tint}" stroke="{accent}"/>'
        '<path d="M8 13h8M8 17h5"/>'
    ),
    "redact": (
        '<rect x="3" y="5" width="18" height="14" rx="1" fill="{tint}" stroke="{accent}"/>'
        '<path d="M5 17L19 7" stroke="{accent}" stroke-width="2.2"/>'
    ),
    "pencil": (
        '<path d="M17 3l4 4L8 20H4v-4L17 3z" fill="{tint}" stroke="{accent}"/>'
    ),
    "pen": (
        '<path d="M12 19l7-7 3 3-7 7-3-3z" fill="{tint}"/>'
        '<path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18" stroke="{accent}"/>'
        '<path d="M2 2l7.586 7.586"/>'
    ),
    "fineliner": (
        '<path d="M4 20l4-1 11-11-3-3L5 16l-1 4z" fill="{tint}"/>'
        '<path d="M14 7l3 3"/><path d="M3 21h1" stroke="{accent}" stroke-width="2.2"/>'
    ),
    "brush": (
        '<path d="M18 3l3 3-8 8-3-3 8-8z" fill="{tint}"/>'
        '<path d="M10 14c-2 0-3 1.5-3 3 0 1.5-1.5 2-3 2 1.5 1.5 4 2 6 1s3-3 2-5l-2-1z" '
        'fill="{accent}" stroke="{accent}"/>'
    ),
    "crayon": (
        '<path d="M16 3l5 5-11 11-5-1-1-5L16 3z" fill="{tint}" stroke="{accent}"/>'
        '<path d="M13 6l5 5M9 10l5 5" stroke="{ink}"/>'
    ),
    "watercolor": (
        '<path d="M12 3s6 6.8 6 11a6 6 0 1 1-12 0c0-4.2 6-11 6-11z" '
        'fill="{tint}" stroke="{accent}"/>'
        '<path d="M9.5 14.5a2.5 2.5 0 0 0 2.5 2.5" stroke="{accent}"/>'
    ),
    "marker": (
        '<path d="M4 20h4l11-11-4-4L4 16v4z" fill="{tint}" stroke="{accent}"/>'
        '<path d="M13 7l4 4"/><path d="M4 20l-1 1h10" stroke="{accent}"/>'
    ),
    "spray": (
        '<rect x="7" y="8" width="8" height="13" rx="2" fill="{tint}" stroke="{accent}"/>'
        '<path d="M9 8V5h4v3"/>'
        '<circle cx="18" cy="4" r="1" fill="{accent}" stroke="none"/>'
        '<circle cx="21" cy="6.5" r="1" fill="{accent}" stroke="none"/>'
        '<circle cx="19.5" cy="9.5" r="1" fill="{accent}" stroke="none"/>'
    ),
    "eraser": (
        '<path d="M20 20H7L3 16a2 2 0 0 1 0-2.8L13.2 3a2 2 0 0 1 2.8 0L21 8'
        'a2 2 0 0 1 0 2.8L12.8 19" fill="{tint}" stroke="{accent}"/>'
    ),
    "polyline_shape": (
        '<path d="M4 18l5-10 6 8 5-10" stroke="{accent}" stroke-width="2"/>'
    ),
    "polygon": (
        '<polygon points="12,3 21,9 18,20 6,20 3,9" fill="{tint}" stroke="{accent}"/>'
    ),
    "rect": (
        '<rect x="3" y="6" width="18" height="12" rx="1" fill="{tint}" stroke="{accent}"/>'
    ),
    "square": (
        '<rect x="5" y="5" width="14" height="14" rx="1" fill="{tint}" stroke="{accent}"/>'
    ),
    "ellipse": (
        '<ellipse cx="12" cy="12" rx="9" ry="6" fill="{tint}" stroke="{accent}"/>'
    ),
    "circle": (
        '<circle cx="12" cy="12" r="8" fill="{tint}" stroke="{accent}"/>'
    ),
    "cloud": (
        '<path d="M7 18a4 4 0 0 1-.8-7.9A5.5 5.5 0 0 1 17 8.5'
        'a3.5 3.5 0 0 1 1 6.9c0 1.4-1.2 2.6-2.7 2.6H7z" fill="{tint}" stroke="{accent}"/>'
    ),
    "custom_shape": (
        '<polygon points="12,2 15,9 22,9 16.5,14 18.5,21 12,17 5.5,21 '
        '7.5,14 2,9 9,9" fill="{tint}" stroke="{accent}"/>'
    ),
    "dim_shape": (
        '<rect x="5" y="6" width="14" height="11" rx="1" fill="{tint}"/>'
        '<path d="M5 20h14M2 6v11" stroke="{accent}" stroke-width="1.9"/>'
    ),
    "native_text": (
        '<rect x="3" y="4" width="14" height="16" rx="1.5" fill="{tint}"/>'
        '<path d="M6 8h8M10 8v8" stroke="{accent}" stroke-width="2"/>'
        '<path d="M15 17l5-5 2 2-5 5H15v-2z" fill="{accent}" stroke="{accent}"/>'
    ),
    "native_objects": (
        '<rect x="3" y="4" width="12" height="12" rx="1.5" fill="{tint}" stroke-dasharray="2 2"/>'
        '<circle cx="16" cy="16" r="5" fill="{tint}" stroke="{accent}"/>'
        '<path d="M14 16h4M16 14v4" stroke="{accent}"/>'
    ),
    "home": (
        '<path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5" fill="{tint}"/>'
        '<path d="M10 20v-5h4v5" stroke="{accent}"/>'
    ),
    "view_tab": (
        '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6z" fill="{tint}"/>'
        '<circle cx="12" cy="12" r="3" fill="{accent}" stroke="{accent}"/>'
    ),
    "comment_tab": (
        '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" '
        'fill="{tint}" stroke="{accent}"/>'
    ),
    "measure_tab": (
        '<rect x="2" y="7" width="20" height="10" rx="1.5" fill="{tint}" stroke="{accent}"/>'
        '<path d="M6 7v4M10 7v3M14 7v4M18 7v3"/>'
    ),
    "processing_tab": (
        '<circle cx="12" cy="12" r="4" fill="{tint}" stroke="{accent}"/>'
        '<path d="M12 2v4M12 18v4M4.9 4.9l2.8 2.8M16.3 16.3l2.8 2.8M2 12h4M18 12h4"/>'
    ),
    "theme": (
        '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" fill="{tint}" stroke="{accent}"/>'
    ),
    "shortcuts": (
        '<rect x="2" y="5" width="20" height="14" rx="2" fill="{tint}"/>'
        '<path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 15h10" stroke="{accent}"/>'
    ),
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" '
        'fill="{tint}" stroke="{accent}"/>'
    ),
    "new_tab": '<path d="M12 5v14M5 12h14" stroke="{accent}" stroke-width="2.2"/>',
    "select_all": (
        '<rect x="4" y="4" width="16" height="16" rx="2" fill="{tint}" stroke="{accent}"/>'
        '<path d="M8 12l3 3 5-6" stroke="{accent}" stroke-width="2"/>'
    ),
    "select_none": '<rect x="4" y="4" width="16" height="16" rx="2" fill="{tint}"/>',
    "invert_sel": (
        '<rect x="4" y="4" width="16" height="16" rx="2" fill="{tint}"/>'
        '<path d="M4 20L20 4" stroke="{accent}" stroke-width="2"/>'
    ),
    "first_page": '<path d="M6 6v12"/><path d="M18 6l-6 6 6 6" stroke="{accent}"/>',
    "prev_page": '<path d="M15 6l-6 6 6 6" stroke="{accent}"/>',
    "next_page": '<path d="M9 6l6 6-6 6" stroke="{accent}"/>',
    "last_page": '<path d="M18 6v12"/><path d="M6 6l6 6-6 6" stroke="{accent}"/>',
    "dock_float": (
        '<rect x="7.5" y="3.5" width="13" height="12" rx="1.8" fill="{tint}" '
        'stroke="{ink}" stroke-width="2.0"/>'
        '<rect x="3.5" y="8.5" width="13" height="12" rx="1.8" fill="{tint}" '
        'stroke="{ink}" stroke-width="2.0"/>'
    ),
    "dock_close": (
        '<path d="M6 6l12 12M18 6l-12 12" stroke="{ink}" stroke-width="2.4"/>'
    ),
}


@lru_cache(maxsize=512)
def _render_icon_pixmap(
    name: str,
    ink: str,
    accent: str,
    tint: str,
    size: int,
    opacity: float = 1.0,
) -> QPixmap:
    body = _ICON_PATHS.get(name, _ICON_PATHS["viewer"])
    fg_svg = (
        f"{_SVG_HEADER}{body}{_SVG_FOOTER}"
        .replace('stroke-width="1.75"', 'stroke-width="1.65"')
        .replace("{ink}", ink)
        .replace("{accent}", accent)
        .replace("{tint}", tint)
    )
    if opacity < 0.99:
        # Neutralize hard-coded white fills inside disabled icons (e.g. save/print)
        fg_svg = fg_svg.replace('fill="#FFFFFF"', f'fill="{tint}"')
    dpr = 2
    src_pixmap = QPixmap(size * dpr, size * dpr)
    src_pixmap.setDevicePixelRatio(float(dpr))
    src_pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(src_pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    QSvgRenderer(QByteArray(fg_svg.encode("utf-8"))).render(
        painter, QRectF(0.0, 0.0, float(size), float(size))
    )
    painter.end()
    if opacity >= 0.99:
        return src_pixmap

    # Composite rendered monochrome pixmap once at uniform alpha so overlapping strokes never darken
    out_pixmap = QPixmap(size * dpr, size * dpr)
    out_pixmap.setDevicePixelRatio(float(dpr))
    out_pixmap.fill(Qt.GlobalColor.transparent)
    out_painter = QPainter(out_pixmap)
    out_painter.setOpacity(opacity)
    out_painter.drawPixmap(0, 0, src_pixmap)
    out_painter.end()
    return out_pixmap


def get_icon(name: str, *, dark: bool = False, size: int = 18) -> QIcon:
    """Return a cached crisp 2x HiDPI 3-color vector SVG ``QIcon`` with Disabled pixmap."""
    px_size = max(12, size)
    ink = "#E2E8F0" if dark else "#1E293B"
    cat = _ICON_CATEGORY.get(name, "neutral")
    acc_l, tint_l, acc_d, tint_d = _PALETTES[cat]
    accent = acc_d if dark else acc_l
    tint = tint_d if dark else tint_l

    normal_pm = _render_icon_pixmap(name, ink, accent, tint, px_size, 1.0)
    disabled_ink = "#94A3B8" if dark else "#64748B"
    disabled_pm = _render_icon_pixmap(
        name,
        disabled_ink,
        disabled_ink,
        "none",
        px_size,
        0.35,
    )
    icon = QIcon()
    icon.addPixmap(normal_pm, QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(normal_pm, QIcon.Mode.Normal, QIcon.State.On)
    icon.addPixmap(disabled_pm, QIcon.Mode.Disabled, QIcon.State.Off)
    icon.addPixmap(disabled_pm, QIcon.Mode.Disabled, QIcon.State.On)
    return icon
