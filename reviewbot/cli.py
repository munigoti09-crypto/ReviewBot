"""Command-line interface for ReviewBot-CLI."""

from __future__ import annotations

import argparse
import inspect
import os
import sys
from typing import Any, Dict, List, Optional

from reviewbot import __version__
from reviewbot.git_handler import (
    GitNotFoundError,
    NoChangesFoundError,
    NotAGitRepositoryError,
    get_git_changes,
)


def create_parser() -> argparse.ArgumentParser:
    """Create and configure the argument parser for ReviewBot-CLI."""
    parser = argparse.ArgumentParser(
        prog="reviewbot",
        description="ReviewBot-CLI: Command-line automated code review tool.",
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
        help="Path to the git repository (defaults to current directory).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        metavar="PATH",
        help="Path to save the generated diff and change report.",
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


def _invoke_pipeline_if_available(changes: Dict[str, Any], args: argparse.Namespace) -> bool:
    """Inspect and adapt to reviewbot.pipeline.run_pipeline if implemented by teammates.

    Returns:
        bool: True if pipeline was found and executed, False if not yet available.
    """
    try:
        import reviewbot.pipeline as pipeline_mod
    except ImportError:
        return False

    if not hasattr(pipeline_mod, "run_pipeline"):
        return False

    run_pipeline = getattr(pipeline_mod, "run_pipeline")
    sig = inspect.signature(run_pipeline)

    kwargs: Dict[str, Any] = {}
    for param_name in sig.parameters:
        if param_name in ("changes", "git_changes", "diff_data"):
            kwargs[param_name] = changes
        elif param_name == "diff":
            kwargs[param_name] = changes.get("diff", "")
        elif param_name == "files":
            kwargs[param_name] = changes.get("files", [])
        elif param_name == "repo_path":
            kwargs[param_name] = changes.get("repo_path", "")
        elif param_name in ("verbose", "v"):
            kwargs[param_name] = args.verbose
        elif param_name in ("output", "output_path"):
            kwargs[param_name] = args.output

    if not kwargs and len(sig.parameters) >= 1:
        pipeline_res = run_pipeline(changes)
    else:
        pipeline_res = run_pipeline(**kwargs)

    if pipeline_res is not None:
        print(f"[ReviewBot] Pipeline completed with result: {pipeline_res}")
    return True


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point for ReviewBot CLI.

    Args:
        argv: List of command line argument strings (defaults to sys.argv[1:]).

    Returns:
        int: Exit status code (0 for success, non-zero for error).
    """
    parser = create_parser()
    args = parser.parse_args(argv)

    try:
        changes = get_git_changes(
            staged=args.staged,
            commit=args.commit,
            target=args.target,
            file_path=args.file,
            repo_path=args.repo,
        )
    except GitNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except NotAGitRepositoryError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except NoChangesFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        if args.verbose:
            import traceback

            traceback.print_exc()
        return 1
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        if args.verbose:
            import traceback

            traceback.print_exc()
        return 1

    files = changes["files"]
    diff_lines = changes["diff"].splitlines()
    added = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
    deleted = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))

    print(f"[ReviewBot] Detected {len(files)} changed file(s):")
    for file_name in files:
        print(f"  - {file_name}")
    print(f"[ReviewBot] Diff summary: +{added} / -{deleted} lines across {len(files)} file(s).")

    if args.output:
        try:
            output_path = os.path.abspath(args.output)
            output_dir = os.path.dirname(output_path)
            if output_dir:
                os.makedirs(output_dir, exist_ok=True)
            with open(output_path, "w", encoding="utf-8") as f:
                f.write("# ReviewBot Change Report\n\n")
                f.write(f"Repository: {changes['repo_path']}\n")
                f.write(f"Changed Files ({len(files)}):\n")
                for fn in files:
                    f.write(f"- {fn}\n")
                f.write(f"\n## Diff Summary\n+{added} / -{deleted} lines across {len(files)} file(s)\n\n")
                f.write("## Diff\n```diff\n")
                f.write(changes["diff"])
                f.write("\n```\n")
            print(f"[ReviewBot] Report successfully saved to: {output_path}")
        except OSError as e:
            print(f"Error writing report to '{args.output}': {e}", file=sys.stderr)
            return 1

    pipeline_executed = _invoke_pipeline_if_available(changes, args)
    if not pipeline_executed:
        print("[ReviewBot] Git change detection succeeded.")
        print("[ReviewBot] AI review stage (reviewbot.pipeline.run_pipeline) is not yet connected.")
        print("[ReviewBot] Teammates are implementing the analysis and AI review pipeline separately.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
