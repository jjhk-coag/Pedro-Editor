"""Shared typed result models for core PDF operations."""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

type MetricValue = int | float | str | bool


class OperationStatus(StrEnum):
    """Outcome classification for a core operation."""

    SUCCESS = "success"
    WARNING = "warning"


@dataclass(frozen=True)
class OperationResult:
    """Structured result returned by every core PDF/image operation."""

    operation: str
    input_paths: tuple[Path, ...]
    output_paths: tuple[Path, ...]
    status: OperationStatus = OperationStatus.SUCCESS
    warnings: tuple[str, ...] = ()
    metrics: dict[str, MetricValue] = field(default_factory=dict)
