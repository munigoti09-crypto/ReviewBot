"""Central integration pipeline for ReviewBot CLI.

Coordinates Work 1 (files & source code), Work 2 (static analysis),
Work 3 (AI fix generation), and Work 4 (validation & reporting).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from reviewbot.ai_agent.agent import generate_fix
from reviewbot.analysis.analyzer import analyze_code
from reviewbot.utils.logger import get_logger
from reviewbot.validation.report_generator import generate_report
from reviewbot.validation.validator import ValidationResult, validate_fix

logger = get_logger("reviewbot.core.pipeline")


def _to_repo_relative(file_path: str, repo_root: Path) -> str:
    """Normalize an absolute or relative path to a POSIX repo-relative path."""
    if not file_path:
        return file_path
    p = Path(file_path)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(repo_root).as_posix()
        except ValueError:
            return p.as_posix()
    return file_path.replace("\\", "/").lstrip("./")


def _format_feedback(val_result: ValidationResult) -> str:
    """Convert a failed ValidationResult into actionable feedback for Work 3."""
    ctx = val_result.failure_context()
    return json.dumps(ctx, indent=2)


def run_pipeline(
    repo_path: str,
    files: list[str],
    source_files: dict[str, str],
    max_retries: int = 2,
    output_format: str = "text",
    output_path: Optional[str] = None,
    run_tests: bool = True,
    verbose: bool = False,
) -> dict[str, Any]:
    """Execute the end-to-end ReviewBot analysis, fix, validation, and reporting pipeline.

    Args:
        repo_path: Path to the project or repository root.
        files: Repository-relative Python file paths to analyze.
        source_files: Mapping of repository-relative file paths to source code.
        max_retries: Maximum retry attempts per failed fix validation (default: 2).
        output_format: Report format ('text' or 'json').
        output_path: Optional path to write the final report.
        run_tests: Whether to run tests during fix validation.
        verbose: Enable verbose logging.

    Returns:
        Dictionary with issues, fixes, validation_results, report, and summary counts.
    """
    repo_root = Path(repo_path).resolve()
    abs_files = [str((repo_root / f).resolve()) for f in files]

    logger.info("Running static analysis on %d file(s)...", len(abs_files))
    raw_issues = analyze_code(abs_files)

    issues: list[dict[str, Any]] = []
    for item in raw_issues:
        normalized = dict(item)
        normalized["file"] = _to_repo_relative(str(item.get("file", "")), repo_root)
        issues.append(normalized)

    actionable_issues = [i for i in issues if i.get("code") != "MISSING_TOOL"]
    missing_tools = [i for i in issues if i.get("code") == "MISSING_TOOL"]
    if missing_tools and verbose:
        for mt in missing_tools:
            logger.warning("Analyzer notice (%s): %s", mt.get("tool"), mt.get("message"))

    fixes: list[dict[str, Any]] = []
    validation_results: list[ValidationResult] = []

    if actionable_issues:
        logger.info(
            "Detected %d actionable issue(s); generating AI fixes...",
            len(actionable_issues),
        )
        initial_fixes = generate_fix(issues=actionable_issues, source_files=source_files)

        issues_by_file: dict[str, list[dict[str, Any]]] = {}
        for issue in actionable_issues:
            issues_by_file.setdefault(issue["file"], []).append(issue)

        for fix in initial_fixes:
            file_rel = _to_repo_relative(str(fix.get("file", "")), repo_root)
            fix["file"] = file_rel
            status = fix.get("status", "failed")

            if status == "unchanged":
                fixes.append(fix)
                continue

            if status != "proposed" or not fix.get("fixed_code"):
                fixes.append(fix)
                validation_results.append(
                    ValidationResult(
                        file_path=file_rel,
                        status="failed",
                        errors=[fix.get("explanation") or "AI fix generation failed."],
                        file_paths=[file_rel] if file_rel else [],
                    )
                )
                continue

            current_fix = fix
            val_result = validate_fix(
                proposed_fix=current_fix,
                project_root=repo_root,
                run_tests=run_tests,
            )

            attempt = 0
            while val_result.status in ("failed", "error") and attempt < max_retries:
                attempt += 1
                logger.info(
                    "Validation failed for '%s' (attempt %d/%d); retrying AI fix...",
                    file_rel,
                    attempt,
                    max_retries,
                )
                feedback = _format_feedback(val_result)
                file_issues = issues_by_file.get(file_rel, [])
                retry_fixes = generate_fix(
                    issues=file_issues,
                    source_files={file_rel: source_files.get(file_rel, current_fix.get("original_code", ""))},
                    feedback=feedback,
                )
                if not retry_fixes:
                    break

                current_fix = retry_fixes[0]
                current_fix["file"] = file_rel
                if current_fix.get("status") != "proposed" or not current_fix.get("fixed_code"):
                    val_result = ValidationResult(
                        file_path=file_rel,
                        status="failed",
                        errors=[current_fix.get("explanation") or "Retry fix generation failed."],
                        file_paths=[file_rel] if file_rel else [],
                    )
                    break

                val_result = validate_fix(
                    proposed_fix=current_fix,
                    project_root=repo_root,
                    run_tests=run_tests,
                )

            fixes.append(current_fix)
            validation_results.append(val_result)
    else:
        logger.info("No actionable static analysis issues detected.")

    fixes_proposed = sum(1 for f in fixes if f.get("status") == "proposed")
    fixes_validated = sum(1 for v in validation_results if v.status == "passed")
    fixes_inconclusive = sum(1 for v in validation_results if v.status == "inconclusive")
    fixes_failed = sum(1 for v in validation_results if v.status in ("failed", "error"))

    metadata = {
        "repository": str(repo_root),
        "files_reviewed": len(files),
        "issues_detected": len(actionable_issues),
        "missing_tool_warnings": len(missing_tools),
        "fixes_proposed": fixes_proposed,
        "fixes_validated": fixes_validated,
        "fixes_inconclusive": fixes_inconclusive,
        "fixes_failed": fixes_failed,
    }

    report = generate_report(
        validation_results=validation_results,
        output_format=output_format,
        output_path=output_path,
        metadata=metadata,
    )

    return {
        "repo_path": str(repo_root),
        "files": files,
        "issues": issues,
        "fixes": fixes,
        "validation_results": validation_results,
        "report": report,
        "summary": {
            "total_issues": len(actionable_issues),
            "fixes_proposed": fixes_proposed,
            "fixes_validated": fixes_validated,
            "fixes_inconclusive": fixes_inconclusive,
            "fixes_failed": fixes_failed,
        },
    }
