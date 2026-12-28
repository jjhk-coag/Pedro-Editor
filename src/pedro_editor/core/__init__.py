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
from pedro_editor.core.flatten import (
    FlattenConfig,
    FlattenMode,
    flatten_pdf,
)
from pedro_editor.core.io_utils import (
    atomic_output_path,
    ensure_safe_output_dir,
    ensure_safe_output_path,
    open_pdf,
    parse_page_range,
)
from pedro_editor.core.models import OperationResult, OperationStatus
from pedro_editor.core.organize import (
    VALID_ROTATION_ANGLES,
    reorder_pages,
    rotate_pages,
)
from pedro_editor.core.pages import (
    BlankDetectionConfig,
    BlankPageInfo,
    delete_pages,
    detect_blank_pages,
    extract_pages,
    remove_blank_pages,
)
from pedro_editor.core.split_merge import (
    SplitConfig,
    SplitMode,
    merge_pdfs,
    split_pdf,
)

__all__ = [
    "SUPPORTED_IMAGE_EXTENSIONS",
    "VALID_ROTATION_ANGLES",
    "BlankDetectionConfig",
    "BlankPageInfo",
    "CompressionConfig",
    "CompressionPreset",
    "ConverterRegistry",
    "CorruptedPdfError",
    "EmptyPdfError",
    "EncryptedPdfError",
    "FlattenConfig",
    "FlattenMode",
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
    "SplitConfig",
    "SplitMode",
    "UnsafeOverwriteError",
    "UnsupportedFormatError",
    "atomic_output_path",
    "compress_pdf",
    "create_default_registry",
    "delete_pages",
    "detect_blank_pages",
    "ensure_safe_output_dir",
    "ensure_safe_output_path",
    "extract_pages",
    "flatten_pdf",
    "images_to_pdf",
    "merge_pdfs",
    "open_pdf",
    "parse_page_range",
    "pdf_to_images",
    "remove_blank_pages",
    "reorder_pages",
    "rotate_pages",
    "split_pdf",
]
