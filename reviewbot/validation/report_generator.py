
"""
ReviewBot CLI - Report Generator

Responsibilities:
- Generate readable terminal reports.
- Generate machine-readable JSON reports.
- Summarize validation results.
- Display errors and individual check outcomes.
- Optionally save reports to files.
"""

from __future__ import annotations

import json

from collections import Counter
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional


# ---------------------------------------------------------
# NORMALIZATION HELPERS
# ---------------------------------------------------------

def _to_dict(value: Any) -> dict[str, Any]:
    """Convert a dictionary or dataclass to a dictionary."""

    if isinstance(value, dict):
        return value.copy()

    # Prefer an explicit to_dict(): it may add derived fields that
    # asdict() would not include, and may flatten wrapper results.
    if hasattr(value, "to_dict"):
        result = value.to_dict()

        if isinstance(result, dict):
            return result

    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)

    raise TypeError(
        "Expected a dictionary, dataclass, or object "
        "providing to_dict()."
    )


def _normalize_results(
    validation_results: Any,
) -> list[dict[str, Any]]:
    """Normalize a single result or an iterable of results."""

    if validation_results is None:
        return []

    if isinstance(validation_results, dict):
        # A dictionary representing a single result.
        if "status" in validation_results:
            return [validation_results.copy()]

        # A report may already contain a results list.
        nested_results = validation_results.get("results")

        if isinstance(nested_results, list):
            return [
                _to_dict(item)
                for item in nested_results
            ]

        raise ValueError(
            "The supplied dictionary does not contain "
            "a validation status or results list."
        )

    if isinstance(validation_results, (str, bytes)):
        raise TypeError(
            "Validation results cannot be a string."
        )

    try:
        items = list(validation_results)
    except TypeError as exc:
        # Support a single result object, such as a ValidationResult
        # or a RetryResult wrapper.
        if hasattr(validation_results, "status") or hasattr(
            validation_results,
            "to_dict",
        ):
            return [_to_dict(validation_results)]

        raise TypeError(
            "Expected one validation result or an iterable "
            "of validation results."
        ) from exc

    return [
        _to_dict(item)
        for item in items
    ]


def _normalize_status(status: Any) -> str:
    """Normalize a validation status for display."""

    if status is None:
        return "unknown"

    return str(status).strip().lower()


def _count_statuses(
    results: list[dict[str, Any]],
) -> Counter:
    """Count validation outcomes."""

    return Counter(
        _normalize_status(item.get("status"))
        for item in results
    )


def _format_duration(value: Any) -> str:
    """Format a duration for display."""

    try:
        return f"{float(value):.2f}s"
    except (TypeError, ValueError):
        return "N/A"


def _as_list(value: Any) -> list[Any]:
    """Coerce an optional report field into a list."""

    if value is None:
        return []

    if isinstance(value, list):
        return value

    if isinstance(value, tuple):
        return list(value)

    return [value]


# ---------------------------------------------------------
# SUMMARY GENERATION
# ---------------------------------------------------------

def _build_summary(
    results: list[dict[str, Any]],
    metadata: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build report summary fields from validation results."""

    statuses = _count_statuses(results)

    summary = {
        "validations_total": len(results),
        "validations_passed": statuses["passed"],
        "validations_failed": statuses["failed"],
        "validations_error": statuses["error"],
        "validations_inconclusive": statuses["inconclusive"],
        "validations_unknown": sum(
            count
            for status, count in statuses.items()
            if status not in {
                "passed",
                "failed",
                "error",
                "inconclusive",
            }
        ),
        "checks_passed": 0,
        "checks_failed": 0,
        "checks_error": 0,
        "checks_inconclusive": 0,
        "files_reviewed": 0,
        "issues_detected": 0,
        "fixes_proposed": len(results),
    }

    reviewed_files = set()

    for result in results:
        file_paths = [
            path
            for path in _as_list(result.get("file_paths"))
            if path
        ]

        if file_paths:
            reviewed_files.update(str(path) for path in file_paths)
        else:
            file_path = result.get("file_path")

            if file_path:
                reviewed_files.add(str(file_path))

        for check in _as_list(result.get("checks")):
            try:
                check_data = _to_dict(check)
            except TypeError:
                # A malformed check entry cannot be summarized.
                continue

            status = _normalize_status(
                check_data.get("status")
            )

            if status == "passed":
                summary["checks_passed"] += 1

            elif status == "failed":
                summary["checks_failed"] += 1

            elif status == "error":
                summary["checks_error"] += 1

            elif status in {
                "inconclusive",
                "skipped",
            }:
                summary["checks_inconclusive"] += 1

    summary["files_reviewed"] = len(reviewed_files)

    if metadata:
        # Preserve externally supplied analysis counts when available.
        for key in (
            "files_reviewed",
            "issues_detected",
            "fixes_proposed",
        ):
            if metadata.get(key) is not None:
                summary[key] = metadata[key]

    return summary


# ---------------------------------------------------------
# TEXT REPORT
# ---------------------------------------------------------

def _format_check(check: dict[str, Any]) -> str:
    """Format one validation check."""

    status = _normalize_status(
        check.get("status")
    ).upper()

    name = check.get("name") or "unnamed_check"

    message = check.get("message", "")

    duration = _format_duration(
        check.get("duration_seconds")
    )

    line = f"[{status}] {name} ({duration})"

    if message:
        line += f"\n    {message}"

    exit_code = check.get("exit_code")

    if exit_code is not None:
        line += f"\n    Exit code: {exit_code}"

    return line


def _format_result(
    result: dict[str, Any],
    index: int,
) -> str:
    """Format one validation result."""

    file_label = result.get("file_path")

    if not file_label:
        file_paths = _as_list(result.get("file_paths"))
        file_label = ", ".join(str(path) for path in file_paths)

    lines = [
        "-" * 60,
        f"VALIDATION #{index}",
        "-" * 60,
        f"File: {file_label or 'Unknown'}",
        f"Status: {_normalize_status(result.get('status')).upper()}",
        f"Duration: {_format_duration(result.get('duration_seconds'))}",
    ]

    attempt_count = result.get("attempt_count")

    if attempt_count is not None:
        attempt_line = (
            f"Attempts: {attempt_count}/"
            f"{result.get('max_attempts') or '?'}"
        )

        if result.get("stopped_reason"):
            attempt_line += f" (stopped: {result['stopped_reason']})"

        lines.append(attempt_line)

    checks = _as_list(result.get("checks"))

    if checks:
        lines.append("")
        lines.append("Checks:")

        for check in checks:
            try:
                formatted = _format_check(_to_dict(check))
            except TypeError:
                formatted = f"[UNKNOWN] {check}"

            lines.append(formatted)

    errors = _as_list(result.get("errors"))

    if errors:
        lines.append("")
        lines.append("Errors:")

        for error in errors:
            lines.append(f"  - {error}")

    return "\n".join(lines)


def _generate_text_report(
    results: list[dict[str, Any]],
    summary: dict[str, Any],
) -> str:
    """Generate the complete terminal report."""

    lines = [
        "=" * 60,
        "                 REVIEWBOT CLI REPORT",
        "=" * 60,
        "",
        "SUMMARY",
        "-" * 60,
        f"Files reviewed:          {summary['files_reviewed']}",
        f"Issues detected:         {summary['issues_detected']}",
        f"Fixes proposed:          {summary['fixes_proposed']}",
        f"Validations passed:      {summary['validations_passed']}",
        f"Validations failed:      {summary['validations_failed']}",
        f"Validation errors:       {summary['validations_error']}",
        f"Inconclusive results:    {summary['validations_inconclusive']}",
        "",
        "CHECK SUMMARY",
        "-" * 60,
        f"Checks passed:           {summary['checks_passed']}",
        f"Checks failed:           {summary['checks_failed']}",
        f"Check execution errors:  {summary['checks_error']}",
        f"Inconclusive checks:     {summary['checks_inconclusive']}",
        "",
    ]

    if results:
        lines.append("VALIDATION DETAILS")

        for index, result in enumerate(results, start=1):
            lines.append(
                _format_result(result, index)
            )
            lines.append("")

    else:
        lines.append(
            "No validation results were provided."
        )
        lines.append("")

    if summary["validations_failed"] > 0:
        lines.append(
            "Some proposed fixes failed validation."
        )

    elif summary["validations_error"] > 0:
        lines.append(
            "Some validations encountered execution errors."
        )

    elif summary["validations_inconclusive"] > 0:
        lines.append(
            "Some validations could not be completed conclusively."
        )

    elif (
        summary["validations_total"] > 0
        and summary["validations_passed"] == summary["validations_total"]
    ):
        lines.append(
            "All recorded validations passed."
        )

    else:
        lines.append(
            "No successful validation has been established."
        )

    lines.extend([
        "",
        "Validation success does not guarantee that a fix "
        "is completely correct or secure.",
        "=" * 60,
    ])

    return "\n".join(lines)


# ---------------------------------------------------------
# JSON REPORT
# ---------------------------------------------------------

def _generate_json_report(
    results: list[dict[str, Any]],
    summary: dict[str, Any],
) -> str:
    """Generate a JSON report."""

    report = {
        "tool": "ReviewBot CLI",
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "summary": summary,
        "results": results,
    }

    return json.dumps(
        report,
        indent=2,
        ensure_ascii=False,
        default=str,
    )


# ---------------------------------------------------------
# PUBLIC REPORT GENERATION FUNCTION
# ---------------------------------------------------------

def generate_report(
    validation_results: Any,
    output_format: str = "text",
    output_path: Optional[str | Path] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> str:
    """
    Generate a ReviewBot report.

    Args:
        validation_results:
            A ValidationResult, dictionary, or iterable of results.

        output_format:
            "text" for terminal output or "json" for JSON output.

        output_path:
            Optional destination file for the generated report.

        metadata:
            Optional analysis metadata, such as files reviewed,
            issues detected, and fixes proposed.

    Returns:
        The generated report as a string.

    This function does not apply or modify source-code fixes.
    """

    if not isinstance(output_format, str):
        raise ValueError(
            "output_format must be 'text' or 'json'."
        )

    normalized_format = output_format.strip().lower()

    if normalized_format not in {"text", "json"}:
        raise ValueError(
            "output_format must be 'text' or 'json'."
        )

    results = _normalize_results(
        validation_results
    )

    summary = _build_summary(
        results,
        metadata=metadata,
    )

    if normalized_format == "json":
        report = _generate_json_report(
            results,
            summary,
        )
    else:
        report = _generate_text_report(
            results,
            summary,
        )

    if output_path is not None:
        destination = Path(output_path).expanduser()

        destination.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        destination.write_text(
            report + "\n",
            encoding="utf-8",
        )

    return report

