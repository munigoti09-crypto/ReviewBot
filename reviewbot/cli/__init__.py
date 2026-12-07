"""CLI & Git integration module for ReviewBot CLI (Work 1)."""

from reviewbot.cli.commands import create_parser, main
from reviewbot.cli.file_reader import get_project_files, get_source_files
from reviewbot.cli.git_handler import (
    GitNotFoundError,
    NoChangesFoundError,
    NotAGitRepositoryError,
    get_git_changes,
    is_git_installed,
    is_git_repo,
)

__all__ = [
    "create_parser",
    "main",
    "get_git_changes",
    "get_source_files",
    "get_project_files",
    "is_git_installed",
    "is_git_repo",
    "GitNotFoundError",
    "NotAGitRepositoryError",
    "NoChangesFoundError",
]
