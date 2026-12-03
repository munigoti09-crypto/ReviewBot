"""Git integration module for ReviewBot-CLI.

Provides safe, subprocess-based Git operations to inspect repository changes,
supporting unstaged, staged, commit-level, and branch/target diffs.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any, Dict, List, Optional


class GitNotFoundError(Exception):
    """Raised when the git executable is not available on the system."""


class NotAGitRepositoryError(Exception):
    """Raised when the specified directory is not a valid Git repository."""


class NoChangesFoundError(Exception):
    """Raised when the requested diff contains no changes."""


def is_git_installed() -> bool:
    """Check if git is installed and accessible in the system PATH.

    Returns:
        bool: True if git is available, False otherwise.
    """
    try:
        res = subprocess.run(
            ["git", "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        return res.returncode == 0
    except (FileNotFoundError, OSError):
        return False


def is_git_repo(repo_path: str = ".") -> bool:
    """Check if the given path is inside a valid Git repository work tree.

    Args:
        repo_path: Path to the directory to check. Defaults to ".".

    Returns:
        bool: True if inside a git repository work tree, False otherwise.
    """
    if not os.path.exists(repo_path) or not os.path.isdir(repo_path):
        return False

    try:
        res = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=repo_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        return res.returncode == 0 and res.stdout.strip() == "true"
    except (FileNotFoundError, OSError):
        return False


def _get_empty_tree_hash(repo_path: str) -> str:
    """Get the empty tree hash for the repository (supports SHA-1 and SHA-256 repos)."""
    try:
        res = subprocess.run(
            ["git", "mktree"],
            input="",
            cwd=repo_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    # Fallback to standard SHA-1 empty tree hash
    return "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _is_valid_revision(revision: str, repo_path: str) -> bool:
    """Check if a given git revision exists in the repository."""
    res = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}"],
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    return res.returncode == 0


def _has_parent_commit(commit: str, repo_path: str) -> bool:
    """Check if the specified commit has a parent (i.e. is not a root commit)."""
    res = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{commit}^"],
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    return res.returncode == 0


def get_git_changes(
    staged: bool = False,
    commit: Optional[str] = None,
    target: Optional[str] = None,
    file_path: Optional[str] = None,
    repo_path: str = ".",
) -> Dict[str, Any]:
    """Retrieve git diff and list of changed files for a repository.

    Args:
        staged: If True, inspect staged changes (git diff --staged).
        commit: Revision or hash. Compares commit with its first parent,
            or against the empty tree if it is a root commit.
        target: Revision or range passed directly to git diff (e.g., 'main..feat').
        file_path: Optional path to restrict the diff to a single file.
        repo_path: Path to the repository. Defaults to current directory (".").

    Returns:
        dict: A dictionary containing:
            {
                "repo_path": str,
                "staged": bool,
                "commit": Optional[str],
                "target": Optional[str],
                "diff": str,
                "files": List[str]
            }

    Raises:
        GitNotFoundError: If git is not installed or not found in PATH.
        NotAGitRepositoryError: If repo_path is not a valid Git repository.
        ValueError: If conflicting options or invalid revisions are provided.
        NoChangesFoundError: If no changes are found for the requested target.
        RuntimeError: If a git subprocess command fails.
    """
    if not is_git_installed():
        raise GitNotFoundError("Git executable not found. Please ensure Git is installed and in your PATH.")

    if not is_git_repo(repo_path):
        raise NotAGitRepositoryError(f"Directory '{repo_path}' is not a valid Git repository.")

    # Validate mutually exclusive diff modes
    active_modes = [
        ("staged", staged),
        ("commit", commit is not None),
        ("target", target is not None),
    ]
    active_count = sum(1 for _, active in active_modes if active)
    if active_count > 1:
        modes_str = ", ".join(name for name, active in active_modes if active)
        raise ValueError(
            f"Conflicting options provided: {modes_str}. Please specify at most one of staged, commit, or target."
        )

    base_diff_cmd: List[str] = ["git", "diff"]
    base_names_cmd: List[str] = ["git", "diff", "--name-only"]

    if staged:
        base_diff_cmd.append("--staged")
        base_names_cmd.append("--staged")
    elif commit is not None:
        if not _is_valid_revision(commit, repo_path):
            raise ValueError(f"Invalid commit revision: '{commit}'")
        if _has_parent_commit(commit, repo_path):
            parent_rev = f"{commit}^"
            base_diff_cmd.extend([parent_rev, commit])
            base_names_cmd.extend([parent_rev, commit])
        else:
            # Root commit: compare against repository empty tree
            empty_tree = _get_empty_tree_hash(repo_path)
            base_diff_cmd.extend([empty_tree, commit])
            base_names_cmd.extend([empty_tree, commit])
    elif target is not None:
        base_diff_cmd.append(target)
        base_names_cmd.append(target)

    # Restrict to a specific file if requested
    if file_path:
        base_diff_cmd.extend(["--", file_path])
        base_names_cmd.extend(["--", file_path])

    diff_res = subprocess.run(
        base_diff_cmd,
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if diff_res.returncode != 0:
        err_msg = diff_res.stderr.strip() or diff_res.stdout.strip()
        raise RuntimeError(f"Git diff command failed: {err_msg}")

    names_res = subprocess.run(
        base_names_cmd,
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if names_res.returncode != 0:
        err_msg = names_res.stderr.strip() or names_res.stdout.strip()
        raise RuntimeError(f"Git diff --name-only command failed: {err_msg}")

    diff_text = diff_res.stdout
    files = [line.strip() for line in names_res.stdout.splitlines() if line.strip()]

    # Check if there are no changes
    if not diff_text.strip() and not files:
        target_desc = (
            "staged changes" if staged
            else f"commit '{commit}'" if commit
            else f"target '{target}'" if target
            else "working directory (unstaged changes)"
        )
        if file_path:
            target_desc += f" for file '{file_path}'"

        msg = (
            f"No changes found for {target_desc}. "
            "Note: Untracked files are not included in diffs until they are staged (run 'git add <file>' to track them)."
        )
        raise NoChangesFoundError(msg)

    return {
        "repo_path": os.path.abspath(repo_path),
        "staged": staged,
        "commit": commit,
        "target": target,
        "diff": diff_text,
        "files": files,
    }
