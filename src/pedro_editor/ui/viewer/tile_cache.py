"""Bounded LRU tile and thumbnail cache for large-format PDF rendering."""

from __future__ import annotations

import math
from collections import OrderedDict

import pymupdf
from PySide6.QtGui import QImage

DEFAULT_MAX_MEMORY_BYTES = 128 * 1024 * 1024
DEFAULT_TILE_SIZE = 512
DEFAULT_MAX_THUMBNAILS = 200
DEFAULT_THUMBNAIL_MAX_DIM = 140

TileKey = tuple[str, int, int, int, int]
ThumbnailKey = tuple[str, int, int]


class PdfTileCache:
    """Bounded LRU cache storing clipped PDF raster tiles and page thumbnails.

    Only the ``pymupdf.Rect`` intersecting a requested tile is rasterized, avoiding
    giant full-page pixmap allocations on A1/A0 sheets at high zoom levels.
    """

    def __init__(
        self,
        *,
        max_memory_bytes: int = DEFAULT_MAX_MEMORY_BYTES,
        tile_size: int = DEFAULT_TILE_SIZE,
        max_thumbnails: int = DEFAULT_MAX_THUMBNAILS,
    ) -> None:
        if max_memory_bytes <= 0:
            raise ValueError("max_memory_bytes must be > 0")
        if tile_size <= 0:
            raise ValueError("tile_size must be > 0")
        if max_thumbnails <= 0:
            raise ValueError("max_thumbnails must be > 0")

        self.max_memory_bytes = max_memory_bytes
        self.tile_size = tile_size
        self.max_thumbnails = max_thumbnails

        self._tiles: OrderedDict[TileKey, tuple[QImage, int]] = OrderedDict()
        self._thumbnails: OrderedDict[ThumbnailKey, QImage] = OrderedDict()
        self._current_bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @property
    def current_bytes(self) -> int:
        """Total memory footprint in bytes of currently cached tiles."""
        return self._current_bytes

    @property
    def tile_count(self) -> int:
        """Number of cached tiles."""
        return len(self._tiles)

    @property
    def thumbnail_count(self) -> int:
        """Number of cached page thumbnails."""
        return len(self._thumbnails)

    @property
    def hits(self) -> int:
        """Cumulative cache hits across tiles and thumbnails."""
        return self._hits

    @property
    def misses(self) -> int:
        """Cumulative cache misses across tiles and thumbnails."""
        return self._misses

    @property
    def evictions(self) -> int:
        """Cumulative LRU evictions across tiles and thumbnails."""
        return self._evictions

    def clear(self) -> None:
        """Release all cached tiles and thumbnails."""
        self._tiles.clear()
        self._thumbnails.clear()
        self._current_bytes = 0

    def invalidate_document(self, doc_key: str) -> None:
        """Evict all cached entries associated with ``doc_key``."""
        tile_keys = [k for k in self._tiles if k[0] == doc_key]
        for key in tile_keys:
            _, size = self._tiles.pop(key)
            self._current_bytes -= size
        thumb_keys = [k for k in self._thumbnails if k[0] == doc_key]
        for key in thumb_keys:
            self._thumbnails.pop(key)

    def _evict_tiles_for_limit(self) -> None:
        while self._current_bytes > self.max_memory_bytes and len(self._tiles) > 1:
            _, (_, evicted_size) = self._tiles.popitem(last=False)
            self._current_bytes -= evicted_size
            self._evictions += 1

    def get_cached_tile(
        self,
        doc_key: str,
        page_index: int,
        zoom: float,
        tile_col: int,
        tile_row: int,
    ) -> QImage | None:
        """Return a cached tile WITHOUT triggering PDF rasterization (for smooth zoom)."""
        if tile_col < 0 or tile_row < 0 or zoom <= 0.0:
            return None
        zoom_milli = max(1, round(zoom * 1000.0))
        key: TileKey = (doc_key, page_index, zoom_milli, tile_col, tile_row)
        cached = self._tiles.get(key)
        if cached is not None:
            self._tiles.move_to_end(key)
            self._hits += 1
            return cached[0]
        return None

    def put_tile(
        self,
        doc_key: str,
        page_index: int,
        zoom_milli: int,
        tile_col: int,
        tile_row: int,
        img: QImage,
    ) -> None:
        """Store an externally rasterized tile (e.g. from an async worker) in the LRU cache."""
        if tile_col < 0 or tile_row < 0 or zoom_milli <= 0 or img.isNull():
            return
        key: TileKey = (doc_key, page_index, zoom_milli, tile_col, tile_row)
        existing = self._tiles.pop(key, None)
        if existing is not None:
            self._current_bytes -= existing[1]
        nbytes = img.sizeInBytes()
        self._tiles[key] = (img, nbytes)
        self._tiles.move_to_end(key)
        self._current_bytes += nbytes
        self._evict_tiles_for_limit()

    def get_overview_image(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        max_dim: int = 1600,
    ) -> QImage:
        """Return a cached medium-resolution full-page overview for lag-free interactive zoom."""
        return self.get_thumbnail(page, doc_key, page_index, max_dim=max_dim)

    def get_tile(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        zoom: float,
        tile_col: int,
        tile_row: int,
    ) -> QImage | None:
        """Return a cached or freshly rendered clipped tile as an owned ``QImage``."""
        if tile_col < 0 or tile_row < 0 or zoom <= 0.0:
            return None

        zoom_milli = max(1, round(zoom * 1000.0))
        key: TileKey = (doc_key, page_index, zoom_milli, tile_col, tile_row)

        cached = self._tiles.get(key)
        if cached is not None:
            self._tiles.move_to_end(key)
            self._hits += 1
            return cached[0]

        actual_zoom = zoom_milli / 1000.0
        page_rect = page.rect
        x0 = page_rect.x0 + (tile_col * self.tile_size) / actual_zoom
        y0 = page_rect.y0 + (tile_row * self.tile_size) / actual_zoom
        x1 = page_rect.x0 + ((tile_col + 1) * self.tile_size) / actual_zoom
        y1 = page_rect.y0 + ((tile_row + 1) * self.tile_size) / actual_zoom

        clip_rect = pymupdf.Rect(x0, y0, x1, y1) & page_rect
        if clip_rect.is_empty or clip_rect.width <= 0.0 or clip_rect.height <= 0.0:
            return None

        self._misses += 1
        matrix = pymupdf.Matrix(actual_zoom, actual_zoom)
        pix = page.get_pixmap(matrix=matrix, clip=clip_rect, alpha=False)
        img = QImage(
            pix.samples,
            pix.width,
            pix.height,
            pix.stride,
            QImage.Format.Format_RGB888,
        ).copy()

        nbytes = img.sizeInBytes()
        self._tiles[key] = (img, nbytes)
        self._tiles.move_to_end(key)
        self._current_bytes += nbytes
        self._evict_tiles_for_limit()
        return img

    def get_thumbnail(
        self,
        page: pymupdf.Page,
        doc_key: str,
        page_index: int,
        max_dim: int = DEFAULT_THUMBNAIL_MAX_DIM,
    ) -> QImage:
        """Return a cached or freshly rendered page thumbnail scaled to ``max_dim``."""
        valid_dim = max(16, int(max_dim))
        key: ThumbnailKey = (doc_key, page_index, valid_dim)

        cached = self._thumbnails.get(key)
        if cached is not None:
            self._thumbnails.move_to_end(key)
            self._hits += 1
            return cached

        self._misses += 1
        page_rect = page.rect
        largest_side = max(page_rect.width, page_rect.height, 1.0)
        scale = min(4.0, valid_dim / largest_side)
        scale = max(1.0 / largest_side, scale)
        matrix = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        img = QImage(
            pix.samples,
            pix.width,
            pix.height,
            pix.stride,
            QImage.Format.Format_RGB888,
        ).copy()

        self._thumbnails[key] = img
        self._thumbnails.move_to_end(key)
        while len(self._thumbnails) > self.max_thumbnails:
            self._thumbnails.popitem(last=False)
            self._evictions += 1
        return img

    def visible_tile_indices(
        self,
        page_rect: pymupdf.Rect,
        exposed_x0: float,
        exposed_y0: float,
        exposed_x1: float,
        exposed_y1: float,
        zoom: float,
    ) -> tuple[int, int, int, int]:
        """Compute inclusive ``(col_start, col_end, row_start, row_end)`` intersecting a rect."""
        zoom_milli = max(1, round(zoom * 1000.0))
        actual_zoom = zoom_milli / 1000.0
        tile_pt = self.tile_size / actual_zoom

        clamped_x0 = max(0.0, exposed_x0)
        clamped_y0 = max(0.0, exposed_y0)
        clamped_x1 = min(page_rect.width, exposed_x1)
        clamped_y1 = min(page_rect.height, exposed_y1)

        col_start = max(0, math.floor(clamped_x0 / tile_pt))
        col_end = max(col_start, math.floor(max(0.0, clamped_x1 - 1e-6) / tile_pt))
        row_start = max(0, math.floor(clamped_y0 / tile_pt))
        row_end = max(row_start, math.floor(max(0.0, clamped_y1 - 1e-6) / tile_pt))
        return col_start, col_end, row_start, row_end
