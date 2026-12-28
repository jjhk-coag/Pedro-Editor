"""Core PDF processing engine (pure backend, zero UI dependencies)."""

from pedro_editor.core.compress import (
    CompressionConfig,
    CompressionPreset,
    compress_pdf,
)
from pedro_editor.core.convert import (
    SUPPORTED_IMAGE_EXTENSIONS,
    ConverterRegistry,
    ImagesToPdfConfig,
    OutputImageFormat,
    PdfToImagesConfig,
    create_default_registry,
    images_to_pdf,
    pdf_to_images,
)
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
    "SUPPORTED_IMAGE_EXTENSIONS",
    "CompressionConfig",
    "CompressionPreset",
    "ConverterRegistry",
    "CorruptedPdfError",
    "EmptyPdfError",
    "EncryptedPdfError",
    "ImagesToPdfConfig",
    "InvalidInputError",
    "InvalidPageRangeError",
    "OperationResult",
    "OperationStatus",
    "OutputExistsError",
    "OutputImageFormat",
    "PdfNotFoundError",
    "PdfToImagesConfig",
    "PedroError",
    "UnsafeOverwriteError",
    "UnsupportedFormatError",
    "atomic_output_path",
    "compress_pdf",
    "create_default_registry",
    "ensure_safe_output_dir",
    "ensure_safe_output_path",
    "images_to_pdf",
    "open_pdf",
    "parse_page_range",
    "pdf_to_images",
]
