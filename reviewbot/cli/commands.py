"""Command-line interface for ReviewBot-CLI (Work 1)."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, List, Optional

from reviewbot import __version__
from reviewbot.cli import ui
from reviewbot.cli.file_reader import get_project_files, get_source_files
from reviewbot.cli.git_handler import (
    GitNotFoundError,
    NoChangesFoundError,
    NotAGitRepositoryError,
    get_git_changes,
)


def create_parser() -> argparse.ArgumentParser:
    """Create and configure the argument parser for ReviewBot-CLI."""
    parser = argparse.ArgumentParser(
        prog="reviewbot",
        description="ReviewBot-CLI: AI-powered automated Python code review tool.",
    )

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--staged",
        action="store_true",
        help="Review staged changes (git diff --staged).",
    )
    mode_group.add_argument(
        "--commit",
        type=str,
        default=None,
        metavar="REVISION",
        help="Review changes introduced by a specific commit.",
    )
    mode_group.add_argument(
        "--target",
        type=str,
        default=None,
        metavar="REVISION_OR_RANGE",
        help="Review changes against a git revision or range (e.g., 'main..feature').",
    )
    mode_group.add_argument(
        "--all",
        dest="full_project",
        action="store_true",
        help="Analyze all Python files in the project (full-project mode).",
    )
    mode_group.add_argument(
        "--unstaged",
        action="store_true",
        help="Review unstaged Git changes.",
    )
    mode_group.add_argument(
        "--chat",
        action="store_true",
        help="Launch interactive AI assistant for the project (default when no flags are given).",
    )

    parser.add_argument(
        "--file",
        type=str,
        default=None,
        metavar="PATH",
        help="Restrict review to a specific file.",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=".",
        metavar="PATH",
        help="Path to the project or git repository (defaults to current directory).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        metavar="PATH",
        help="Path to save the generated report.",
    )
    parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        dest="output_format",
        help="Report output format: 'text' (default) or 'json'.",
    )
    parser.add_argument(
        "--no-tests",
        action="store_true",
        help="Skip running the project's test suite during fix validation.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose output with diagnostic details.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"reviewbot {__version__}",
        help="Show program's version number and exit.",
    )

    return parser


def _invoke_pipeline(
    repo_path: str,
    files: List[str],
    source_files: Dict[str, str],
    args: argparse.Namespace,
) -> Dict[str, Any]:
    """Invoke the central ReviewBot pipeline."""
    from reviewbot.core.pipeline import run_pipeline

    return run_pipeline(
        repo_path=repo_path,
        files=files,
        source_files=source_files,
        output_format=args.output_format,
        output_path=args.output,
        run_tests=not args.no_tests,
        verbose=args.verbose,
    )


def _describe_mode(args: argparse.Namespace) -> str:
    """Return a human-readable label for the selected review mode."""
    if args.full_project:
        return "Full Project"
    if args.staged:
        return "Git Staged"
    if args.commit:
        return f"Commit ({args.commit})"
    if args.target:
        return f"Git Target ({args.target})"
    return "Git Unstaged"


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point for ReviewBot CLI.

    Args:
        argv: List of command line argument strings (defaults to sys.argv[1:]).

    Returns:
        int: Exit status code (0 for success, non-zero for error).
    """
    parser = create_parser()
    args = parser.parse_args(argv)

    repo_path = os.path.abspath(args.repo)
    has_review_flags = any([
        args.staged,
        args.commit,
        args.target,
        args.full_project,
        args.unstaged,
        args.file,
        args.output,
        args.output_format == "json",
    ])
    if args.chat or not has_review_flags:
        from reviewbot.cli.chat import run_interactive_chat

        return run_interactive_chat(repo_path=repo_path)

    is_json = args.output_format == "json"
    mode_label = _describe_mode(args)
    files: List[str] = []

    if not is_json:
        ui.print_banner(version=__version__, mode=mode_label, repo_path=repo_path)

    if args.full_project:
        try:
            with ui.stage_spinner("Scanning project Python files..."):
                files = get_project_files(repo_path=repo_path, file_path=args.file)
        except (FileNotFoundError, ValueError) as exc:
            ui.print_error(str(exc))
            return 1
        if not files:
            if not is_json:
                ui.print_info(f"No Python files found in '{repo_path}'.")
            return 0
        if not is_json:
            ui.print_scan_summary(files=files, mode_label=mode_label)
    else:
        try:
            with ui.stage_spinner("Inspecting Git changes..."):
                changes = get_git_changes(
                    staged=args.staged,
                    commit=args.commit,
                    target=args.target,
                    file_path=args.file,
                    repo_path=repo_path,
                )
        except (GitNotFoundError, NotAGitRepositoryError, NoChangesFoundError) as exc:
            ui.print_error(str(exc))
            return 1
        except ValueError as exc:
            ui.print_error(str(exc))
            return 2
        except RuntimeError as exc:
            ui.print_error(str(exc))
            if args.verbose:
                import traceback
                traceback.print_exc()
            return 1
        except Exception as exc:
            ui.print_error(f"Unexpected error: {exc}")
            if args.verbose:
                import traceback
                traceback.print_exc()
            return 1

        all_changed = changes["files"]
        files = [f for f in all_changed if f.endswith(".py")]
        diff_lines = changes["diff"].splitlines()
        added = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
        deleted = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))

        if not is_json:
            ui.print_scan_summary(
                files=files,
                mode_label=mode_label,
                diff_stats=(len(all_changed), added, deleted),
            )

        if not files:
            if not is_json:
                ui.print_info("No changed Python files to review.")
            return 0

    source_files = get_source_files(repo_path=repo_path, file_paths=files)
    if not source_files:
        if not is_json:
            ui.print_info("No readable Python source files found (files may have been deleted).")
        return 0

    try:
        if is_json:
            result = _invoke_pipeline(
                repo_path=repo_path,
                files=list(source_files.keys()),
                source_files=source_files,
                args=args,
            )
        else:
            with ui.stage_spinner("Running static analysis, AI review, and fix validation..."):
                result = _invoke_pipeline(
                    repo_path=repo_path,
                    files=list(source_files.keys()),
                    source_files=source_files,
                    args=args,
                )
    except Exception as exc:
        ui.print_error(f"Error running ReviewBot pipeline: {exc}")
        if args.verbose:
            import traceback
            traceback.print_exc()
        return 1

    if is_json:
        report_text = result.get("report", "")
        if report_text:
            print(report_text)
        return 0

    ui.print_pipeline_stages(result)
    ui.print_issues_table(result.get("issues", []))
    ui.print_fixes_and_validations(
        fixes=result.get("fixes", []),
        validation_results=result.get("validation_results", []),
    )

    saved_path = os.path.abspath(args.output) if args.output else None
    ui.print_final_summary(result, output_path=saved_path)

    validated_fixes = ui.get_validated_fixes(
        fixes=result.get("fixes", []),
        validation_results=result.get("validation_results", []),
    )
    if ui.confirm_apply_fixes(validated_fixes):
        from reviewbot.validation.validator import apply_fix

        for fix in validated_fixes:
            apply_res = apply_fix(
                proposed_fix=fix,
                project_root=repo_path,
                confirm=lambda _diff: True,
                backup=False,
            )
            if apply_res.applied:
                applied_path = os.path.abspath(os.path.join(repo_path, str(fix.get("file", ""))))
                ui.console.print(f"[green]✓ Applied fix to {applied_path}[/green]")
            else:
                msg = getattr(apply_res, "message", None) or f"Could not apply fix to {fix.get('file')}"
                ui.print_error(msg)

    return 0


if __name__ == "__main__":
    sys.exit(main())
