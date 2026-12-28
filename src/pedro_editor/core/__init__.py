"""Core PDF processing engine (pure backend, zero UI dependencies)."""

from pedro_editor.core.exceptions import (
    CorruptedPdfError,
    EmptyPdfError,
    EncryptedPdfError,
    InvalidInputError,
    InvalidPageRangeError,
    OutputExistsError,
    PdfNotFoundError,
    PedroError,
    UnsafeOverwriteError,
    UnsupportedFormatError,
)
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_dir,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import OperationResult, OperationStatus

__all__ = [
    "CorruptedPdfError",
    "EmptyPdfError",
    "EncryptedPdfError",
    "InvalidInputError",
    "InvalidPageRangeError",
    "OperationResult",
    "OperationStatus",
    "OutputExistsError",
    "PdfNotFoundError",
    "PedroError",
    "UnsafeOverwriteError",
    "UnsupportedFormatError",
    "atomic_output_path",
    "ensure_safe_output_dir",
    "ensure_safe_output_path",
    "open_pdf",
    "parse_page_range",
]
