"""Domain exception hierarchy for Pedro-Editor core operations."""


class PedroError(Exception):
    """Base exception for all Pedro-Editor core errors."""


class InvalidInputError(PedroError):
    """Raised when input arguments or source files fail validation."""


class PdfNotFoundError(InvalidInputError):
    """Raised when a requested PDF file does not exist or is not a regular file."""


class CorruptedPdfError(InvalidInputError):
    """Raised when a PDF file cannot be parsed or is structurally corrupted."""


class EncryptedPdfError(InvalidInputError):
    """Raised when a PDF requires a password or the provided password is incorrect."""


class EmptyPdfError(InvalidInputError):
    """Raised when a PDF contains zero pages."""


class UnsupportedFormatError(InvalidInputError):
    """Raised when a file extension or target format is not supported."""


class InvalidPageRangeError(InvalidInputError):
    """Raised when a page range specification is malformed or out of bounds."""


class UnsafeOverwriteError(PedroError):
    """Raised when an operation attempts to overwrite one of its own input files."""


class OutputExistsError(PedroError):
    """Raised when an output path already exists and allow_overwrite is False."""
