"""Source file discovery and reading utilities for ReviewBot CLI (Work 1)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

IGNORED_DIRS = frozenset({
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "ENV",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "build",
    "dist",
})


def get_project_files(
    repo_path: str = ".",
    file_path: Optional[str] = None,
) -> list[str]:
    """Collect repository-relative Python (.py) file paths in a project.

    Args:
        repo_path: Root directory of the project or repository.
        file_path: Optional specific file path (relative to repo_path or absolute)
            to restrict collection to.

    Returns:
        Sorted list of repository-relative POSIX-style Python file paths.

    Raises:
        FileNotFoundError: If repo_path or the specified file_path does not exist.
        ValueError: If file_path is outside repo_path or not a Python file.
    """
    root = Path(repo_path).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Repository directory not found: '{repo_path}'")

    if file_path is not None:
        candidate = Path(file_path)
        target = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"Target file not found: '{file_path}'")
        try:
            rel = target.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError(f"File '{file_path}' is outside repository '{repo_path}'.") from exc
        if target.suffix != ".py":
            raise ValueError(f"Target file '{file_path}' is not a Python (.py) file.")
        return [rel]

    python_files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")
        )
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                full_path = Path(dirpath) / filename
                python_files.append(full_path.relative_to(root).as_posix())

    return sorted(python_files)


def get_source_files(
    repo_path: str,
    file_paths: list[str],
    python_only: bool = True,
) -> dict[str, str]:
    """Read source contents for the given repository-relative file paths.

    Missing or deleted files (e.g. from git diff) are safely skipped.

    Args:
        repo_path: Root directory of the project or repository.
        file_paths: List of repository-relative file paths.
        python_only: If True, only include `.py` files.

    Returns:
        Dictionary mapping normalized POSIX relative paths to file contents.
    """
    root = Path(repo_path).resolve()
    sources: dict[str, str] = {}

    for raw_path in file_paths:
        norm_rel = raw_path.replace("\\", "/").lstrip("./")
        if python_only and not norm_rel.endswith(".py"):
            continue

        target = (root / norm_rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            # Reject path traversal outside repo root
            continue

        if not target.is_file():
            continue

        with open(target, "r", encoding="utf-8", errors="replace", newline="") as handle:
            sources[norm_rel] = handle.read()

    return sources
