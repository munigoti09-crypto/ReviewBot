"""Validation & Reporting module for ReviewBot CLI (Work 4)."""

from reviewbot.validation.report_generator import generate_report
from reviewbot.validation.validator import (
    CheckResult,
    FileChange,
    RetryResult,
    ValidationError,
    ValidationResult,
    apply_fix,
    build_fix_diff,
    confirm_in_terminal,
    validate_fix,
    validate_with_retry,
)

__all__ = [
    "validate_fix",
    "apply_fix",
    "validate_with_retry",
    "build_fix_diff",
    "confirm_in_terminal",
    "generate_report",
    "CheckResult",
    "FileChange",
    "RetryResult",
    "ValidationError",
    "ValidationResult",
]
