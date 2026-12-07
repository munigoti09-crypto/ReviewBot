"""
ReviewBot CLI - Code Fix Validator

Responsibilities:
- Receive AI-generated fixes, for one file or several files.
- Validate proposed file paths.
- Create an isolated project copy.
- Apply proposed changes to the copy.
- Check Python syntax.
- Run configured tests.
- Retry failed fixes, feeding failure details back to the AI step.
- Preview and apply validated fixes to the original project.
- Capture validation results and errors.

This module does not modify the original project files unless
apply_fix() is explicitly called and confirmed.

File contents are read and written byte-for-byte: line endings are never
translated. original_code must therefore match the file exactly, and
fixed_code is written exactly as supplied.
"""

from __future__ import annotations

import ast
import difflib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence


# ---------------------------------------------------------
# DATA MODELS
# ---------------------------------------------------------

@dataclass
class CheckResult:
    """Result of an individual validation check."""

    name: str
    status: str
    message: str = ""
    duration_seconds: float = 0.0
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""


@dataclass
class FileChange:
    """One file's worth of a proposed fix."""

    file_path: str
    fixed_code: str
    original_code: Optional[str] = None


@dataclass
class ValidationResult:
    """Complete result of validating one proposed fix."""

    file_path: str
    status: str
    checks: list[CheckResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    file_paths: list[str] = field(default_factory=list)

    @property
    def checks_passed(self) -> int:
        return sum(check.status == "passed" for check in self.checks)

    @property
    def checks_failed(self) -> int:
        return sum(check.status == "failed" for check in self.checks)

    @property
    def checks_inconclusive(self) -> int:
        return sum(
            check.status in {"error", "inconclusive", "skipped"}
            for check in self.checks
        )

    def failure_context(
        self,
        max_output_chars: int = 2000,
    ) -> dict[str, Any]:
        """
        Summarize why validation did not pass.

        The returned dictionary is intended to be handed back to the
        AI step so it can generate a corrected fix. Command output is
        truncated from the start, keeping the end of a traceback.
        """

        return {
            "file_path": self.file_path,
            "files": list(self.file_paths),
            "status": self.status,
            "errors": list(self.errors),
            "checks": [
                {
                    "name": check.name,
                    "status": check.status,
                    "message": check.message,
                    "exit_code": check.exit_code,
                    "stdout": _tail(check.stdout, max_output_chars),
                    "stderr": _tail(check.stderr, max_output_chars),
                }
                for check in self.checks
                if check.status != "passed"
            ],
        }

    def to_dict(self) -> dict[str, Any]:
        """Convert the result into a JSON-serializable dictionary."""

        result = asdict(self)

        result["checks_passed"] = self.checks_passed
        result["checks_failed"] = self.checks_failed
        result["checks_inconclusive"] = self.checks_inconclusive

        return result


@dataclass
class RetryResult:
    """Outcome of validating a fix with retries."""

    final: ValidationResult
    attempts: list[ValidationResult] = field(default_factory=list)
    max_attempts: int = 1
    stopped_reason: str = ""
    final_fix: Any = None

    @property
    def attempt_count(self) -> int:
        return len(self.attempts)

    @property
    def status(self) -> str:
        """Validation status of the final attempt."""

        return self.final.status

    @property
    def passed(self) -> bool:
        return self.final.status == "passed"

    def to_dict(self) -> dict[str, Any]:
        """
        Flatten into one report entry, with the retry history attached.

        The shape matches ValidationResult so existing reporters can
        consume it without further changes. History output is truncated
        so a long test log cannot bloat a JSON report.
        """

        result = self.final.to_dict()

        result["attempt_count"] = self.attempt_count
        result["max_attempts"] = self.max_attempts
        result["stopped_reason"] = self.stopped_reason
        result["attempts"] = [
            _compact_result(attempt)
            for attempt in self.attempts
        ]

        return result


@dataclass
class ApplyResult:
    """Outcome of applying a validated fix to the original project."""

    file_path: str
    applied: bool
    status: str
    message: str = ""
    diff: str = ""
    backup_path: Optional[str] = None
    file_paths: list[str] = field(default_factory=list)
    applied_files: list[str] = field(default_factory=list)
    backup_paths: list[str] = field(default_factory=list)


# ---------------------------------------------------------
# EXCEPTIONS
# ---------------------------------------------------------

class ValidationError(Exception):
    """Raised when a proposed fix cannot be validated safely."""


# ---------------------------------------------------------
# SMALL HELPERS
# ---------------------------------------------------------

def _tail(value: str, limit: int) -> str:
    """Return the last `limit` characters of command output."""

    if limit <= 0:
        return ""

    text = value or ""

    if len(text) <= limit:
        return text

    return "...[truncated]...\n" + text[-limit:]


def _compact_result(
    result: ValidationResult,
    max_output_chars: int = 2000,
) -> dict[str, Any]:
    """Convert a result for retry history, bounding command output."""

    data = result.to_dict()

    for check in data.get("checks", []):
        check["stdout"] = _tail(check.get("stdout") or "", max_output_chars)
        check["stderr"] = _tail(check.get("stderr") or "", max_output_chars)

    return data


def _get_fix_value(
    proposed_fix: Any,
    key: str,
    default: Any = None,
) -> Any:
    """
    Read a field from either a dictionary or a data model.

    This provides a provisional interface until the team
    finalizes the shared schemas.py contract.
    """

    if isinstance(proposed_fix, dict):
        return proposed_fix.get(key, default)

    return getattr(proposed_fix, key, default)


def _described(
    file_path: str,
    message: str,
    is_multi_file: bool,
) -> str:
    """Prefix a message with its file path for multi-file fixes."""

    return f"{file_path}: {message}" if is_multi_file else message


# ---------------------------------------------------------
# PATH AND INPUT VALIDATION
# ---------------------------------------------------------

def _normalize_project_root(project_root: str | Path) -> Path:
    """Return the absolute path of the project directory."""

    root = Path(project_root).expanduser().resolve()

    if not root.exists():
        raise ValidationError(
            f"Project directory does not exist: {root}"
        )

    if not root.is_dir():
        raise ValidationError(
            f"Project root must be a directory: {root}"
        )

    return root


def _validate_relative_path(file_path: str) -> Path:
    """
    Validate a relative project file path.

    Absolute paths and paths containing parent-directory
    traversal are rejected.
    """

    if not isinstance(file_path, str) or not file_path.strip():
        raise ValidationError("A valid file_path is required.")

    candidate = Path(file_path)

    if candidate.is_absolute() or candidate.root:
        raise ValidationError(
            "Absolute file paths are not allowed."
        )

    if candidate.drive:
        raise ValidationError(
            "Drive-qualified file paths are not allowed."
        )

    if ".." in candidate.parts:
        raise ValidationError(
            "Parent-directory traversal is not allowed."
        )

    if candidate == Path("."):
        raise ValidationError(
            "The proposed fix must target a file."
        )

    return candidate


def _normalize_fix(proposed_fix: Any) -> list[FileChange]:
    """
    Normalize a single-file or multi-file fix into a list of changes.

    Accepted shapes:
        {"file_path": str, "fixed_code": str, "original_code": str}
        {"files": [ {file_path, fixed_code, original_code}, ... ]}
        [ {file_path, fixed_code, original_code}, ... ]
        An object exposing the same attributes as the dictionaries.

    Every file path is validated here, and duplicate paths are
    rejected so a fix can never describe the same file twice.
    """

    if isinstance(proposed_fix, (list, tuple)):
        entries: Any = list(proposed_fix)
        has_single_file_fields = False
    else:
        entries = _get_fix_value(proposed_fix, "files", None)

        has_single_file_fields = (
            _get_fix_value(proposed_fix, "file_path", None) is not None
            or _get_fix_value(proposed_fix, "file", None) is not None
            or _get_fix_value(proposed_fix, "fixed_code", None) is not None
        )

    if entries is None:
        entries = [proposed_fix]

    elif not isinstance(entries, (list, tuple)):
        raise ValidationError(
            "files must be a list of file changes."
        )

    elif has_single_file_fields:
        raise ValidationError(
            "Provide either file_path/fixed_code or files, not both."
        )

    if not entries:
        raise ValidationError(
            "The proposed fix must contain at least one file."
        )

    changes: list[FileChange] = []
    seen_paths: set[str] = set()

    for entry in entries:
        file_path = _get_fix_value(entry, "file_path", None)
        if file_path is None:
            file_path = _get_fix_value(entry, "file", "")

        fixed_code = _get_fix_value(entry, "fixed_code")
        original_code = _get_fix_value(entry, "original_code")

        normalized_path = _validate_relative_path(file_path).as_posix()

        fix_status = _get_fix_value(entry, "status", None)
        if isinstance(fix_status, str) and fix_status.strip().lower() == "failed":
            explanation = _get_fix_value(entry, "explanation", "")
            raise ValidationError(
                explanation or f"Fix generation failed for {normalized_path}."
            )

        if normalized_path in seen_paths:
            raise ValidationError(
                "The fix contains more than one change for "
                f"{normalized_path}."
            )

        seen_paths.add(normalized_path)

        if not isinstance(fixed_code, str):
            raise ValidationError(
                f"fixed_code must be a string for {normalized_path}."
            )

        if original_code is not None and not isinstance(original_code, str):
            raise ValidationError(
                f"original_code must be a string for {normalized_path}."
            )

        changes.append(
            FileChange(
                file_path=normalized_path,
                fixed_code=fixed_code,
                original_code=original_code,
            )
        )

    return changes


def _fix_label(changes: Sequence[FileChange]) -> str:
    """Return a display label for a set of file changes."""

    return ", ".join(change.file_path for change in changes)


def _fix_signature(proposed_fix: Any) -> Optional[tuple]:
    """Return a comparable signature, or None when the fix is invalid."""

    try:
        changes = _normalize_fix(proposed_fix)
    except ValidationError:
        return None

    return tuple(
        (change.file_path, change.fixed_code, change.original_code)
        for change in changes
    )


def _resolve_project_target(
    project_root: Path,
    file_path: str,
) -> Path:
    """Resolve a proposed file path inside the project root."""

    relative_path = _validate_relative_path(file_path)
    unresolved = project_root / relative_path

    if unresolved.is_symlink():
        raise ValidationError(
            "Symbolic-link targets are not accepted."
        )

    target = unresolved.resolve()

    try:
        target.relative_to(project_root)
    except ValueError as exc:
        raise ValidationError(
            "The proposed file path escapes the project directory."
        ) from exc

    if target.is_symlink():
        raise ValidationError(
            "Symbolic-link targets are not accepted."
        )

    if target.exists() and not target.is_file():
        raise ValidationError(
            "The proposed target is not a regular file."
        )

    return target


# ---------------------------------------------------------
# FILE IO (LINE ENDINGS PRESERVED)
# ---------------------------------------------------------

def _read_text(path: Path) -> str:
    """Read a UTF-8 file without translating line endings."""

    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            return handle.read()
    except UnicodeDecodeError as exc:
        raise ValidationError(
            f"{path.name} is not valid UTF-8: {exc}"
        ) from exc
    except OSError as exc:
        raise ValidationError(
            f"Unable to read {path.name}: {exc}"
        ) from exc


def _write_text(path: Path, text: str) -> None:
    """Write a UTF-8 file exactly as supplied, without translation."""

    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _read_current_code(target: Path) -> Optional[str]:
    """Read the current contents of a project file, or None if absent."""

    if not target.exists():
        return None

    if not target.is_file():
        raise ValidationError(
            "The proposed target is not a regular file."
        )

    try:
        return _read_text(target)
    except ValidationError as exc:
        raise ValidationError(
            "The target file cannot be compared safely: "
            f"{exc}"
        ) from exc


def _next_backup_path(target: Path) -> Path:
    """
    Return a free backup path next to the target.

    Existing backups are never overwritten, so the first apply in a
    session keeps the genuine original.
    """

    candidate = target.with_name(target.name + ".bak")
    counter = 1

    while candidate.exists():
        candidate = target.with_name(
            f"{target.name}.bak.{counter}"
        )
        counter += 1

    return candidate


# ---------------------------------------------------------
# PROJECT COPY
# ---------------------------------------------------------

IGNORED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".eggs",
    ".hypothesis",
    "htmlcov",
    "build",
    "dist",
    "node_modules",
}


def _ignore_project_entries(
    directory: str,
    names: list[str],
) -> set[str]:
    """Exclude common generated files and environment folders."""

    ignored = {
        name
        for name in names
        if name in IGNORED_DIRECTORIES
    }

    ignored.update(
        name
        for name in names
        if name.endswith(".pyc") or name.endswith(".egg-info")
    )

    return ignored


def _copy_project(
    project_root: Path,
    destination: Path,
) -> None:
    """
    Copy the project into a temporary validation workspace.

    Symbolic links are not copied as links. The copied
    workspace is for validation, not a security sandbox.
    """

    shutil.copytree(
        project_root,
        destination,
        ignore=_ignore_project_entries,
        symlinks=False,
    )


# ---------------------------------------------------------
# APPLY PROPOSED FIX (WORKSPACE COPY)
# ---------------------------------------------------------

def _apply_proposed_fix(
    workspace: Path,
    file_path: str,
    fixed_code: str,
    original_code: Optional[str] = None,
) -> None:
    """
    Apply complete replacement file contents in the workspace.

    The initial implementation supports complete file contents.
    Unified Git patch support can be added after Work 3's
    output format is finalized.
    """

    target = _resolve_project_target(workspace, file_path)

    if original_code is not None:
        if not target.exists():
            if original_code != "":
                raise ValidationError(
                    "The original file does not exist in the validation workspace."
                )
        elif _read_text(target) != original_code:
            raise ValidationError(
                "The original file differs from the expected baseline."
            )

    target.parent.mkdir(parents=True, exist_ok=True)

    _write_text(target, fixed_code)


# ---------------------------------------------------------
# DIFF PREVIEW AND APPLY TO ORIGINAL PROJECT
# ---------------------------------------------------------

def _diff_lines(text: str) -> list[str]:
    """Split text for a readable diff, dropping CR from CRLF."""

    lines = [
        line[:-2] + "\n" if line.endswith("\r\n") else line
        for line in text.splitlines(keepends=True)
    ]

    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"

    return lines


def _build_diff(
    project_root: Path,
    file_path: str,
    fixed_code: str,
) -> tuple[Path, Optional[str], str]:
    """Return the target path, its current contents, and a unified diff."""

    if not isinstance(fixed_code, str):
        raise ValidationError(
            "fixed_code must contain the complete proposed file contents."
        )

    target = _resolve_project_target(project_root, file_path)
    current_code = _read_current_code(target)

    relative_label = target.relative_to(project_root).as_posix()

    from_label = (
        "/dev/null"
        if current_code is None
        else f"a/{relative_label}"
    )
    to_label = f"b/{relative_label}"

    diff = "".join(
        difflib.unified_diff(
            _diff_lines(current_code or ""),
            _diff_lines(fixed_code),
            fromfile=from_label,
            tofile=to_label,
            lineterm="\n",
        )
    )

    if not diff and current_code != fixed_code:
        # New empty file or line-ending / trailing-newline-only change.
        diff = f"--- {from_label}\n+++ {to_label}\n"

    return target, current_code, diff


def _baseline_problem(
    change: FileChange,
    current_code: Optional[str],
    require_baseline: bool,
) -> Optional[tuple[str, str]]:
    """Return (status, message) when a file is not safe to overwrite."""

    if current_code is None:
        if change.original_code not in (None, ""):
            return (
                "stale",
                "The target file does not exist, but original_code was "
                "provided. The project changed since validation.",
            )
        return None

    if change.original_code is None:
        if require_baseline:
            return (
                "error",
                "apply_fix requires original_code so the file can be "
                "confirmed unchanged since validation.",
            )
        return None

    if current_code != change.original_code:
        return (
            "stale",
            "The target file changed since the fix was validated. "
            "Re-validate the fix before applying it; line endings and "
            "whitespace must match exactly.",
        )

    return None


def build_fix_diff(
    proposed_fix: Any,
    project_root: str | Path,
) -> str:
    """
    Return a unified diff for the proposed fix without writing anything.

    Multi-file fixes produce one concatenated diff, one section per
    changed file. An empty string means the fix makes no changes.
    """

    changes = _normalize_fix(proposed_fix)
    root = _normalize_project_root(project_root)

    return "".join(
        diff
        for _, _, diff in (
            _build_diff(root, change.file_path, change.fixed_code)
            for change in changes
        )
        if diff
    )


def confirm_in_terminal(
    diff: str,
    prompt: str = "Apply this change?",
) -> bool:
    """Print a diff and ask the developer to confirm it."""

    print(diff if diff else "No changes to apply.")

    try:
        answer = input(f"{prompt} [y/N]: ")
    except EOFError:
        return False

    return answer.strip().lower() in {"y", "yes"}


def apply_fix(
    proposed_fix: Any,
    project_root: str | Path,
    confirm: Optional[Callable[[str], bool]] = None,
    dry_run: bool = False,
    backup: bool = True,
    require_baseline: bool = True,
) -> ApplyResult:
    """
    Preview or apply a validated fix to the original project.

    The fix may change one file or several. Every file is checked
    before anything is written, so a single stale or unsafe path
    rejects the whole change.

    Args:
        proposed_fix:
            Dictionary, list, or data model describing one file
            (file_path, fixed_code, original_code) or several files
            (files: [...]).

        project_root:
            Root directory of the project to modify.

        confirm:
            Callback receiving the combined unified diff and returning
            True to write the changes. Without it, nothing is written;
            use confirm_in_terminal() to prompt in a CLI.

        dry_run:
            Build the diff and stop before confirmation or writing.

        backup:
            Save each current file next to its target as ``<name>.bak``,
            or ``<name>.bak.N`` when a backup already exists.

        require_baseline:
            Refuse to apply when original_code is missing for an
            existing file, so a fix is never written over content it
            was not validated against.

    Returns:
        ApplyResult with status "previewed", "rejected", "stale",
        "applied", or "error". The diff is always populated.
    """

    result = ApplyResult(
        file_path="",
        applied=False,
        status="error",
    )

    try:
        changes = _normalize_fix(proposed_fix)

        result.file_path = _fix_label(changes)
        result.file_paths = [change.file_path for change in changes]

        root = _normalize_project_root(project_root)
        is_multi_file = len(changes) > 1

        # Inspect every file before writing anything.
        planned: list[
            tuple[FileChange, Path, Optional[str], str]
        ] = []

        for change in changes:
            try:
                target, current_code, diff = _build_diff(
                    root,
                    change.file_path,
                    change.fixed_code,
                )
            except ValidationError as exc:
                raise ValidationError(
                    _described(change.file_path, str(exc), is_multi_file)
                ) from exc

            problem = _baseline_problem(
                change,
                current_code,
                require_baseline,
            )

            if problem is not None:
                result.status, message = problem
                result.message = _described(
                    change.file_path,
                    message,
                    is_multi_file,
                )
                return result

            planned.append((change, target, current_code, diff))

        result.diff = "".join(diff for _, _, _, diff in planned if diff)
        has_changes = any(
            current_code != change.fixed_code
            for change, _, current_code, _ in planned
        )

        if dry_run:
            result.status = "previewed"
            result.message = (
                "Preview only; nothing was written."
                if has_changes
                else "Preview only; no changes are required."
            )
            return result

        if not has_changes:
            result.status = "applied"
            result.message = "No changes were required."
            return result

        if confirm is None:
            result.status = "rejected"
            result.message = (
                "No confirmation callback was provided; nothing was written."
            )
            return result

        if not confirm(result.diff):
            result.status = "rejected"
            result.message = "The developer rejected the change."
            return result

        written: list[tuple[Path, Optional[str], Optional[Path]]] = []

        try:
            for change, target, current_code, diff in planned:
                if current_code == change.fixed_code:
                    continue

                # Re-check immediately before writing: an editor or a
                # git checkout may have touched the file while the
                # developer was reading the diff.
                if _read_current_code(target) != current_code:
                    raise ValidationError(
                        f"{change.file_path} changed while the fix was "
                        "being applied."
                    )

                backup_path: Optional[Path] = None
                if backup and current_code is not None:
                    backup_path = _next_backup_path(target)
                    _write_text(backup_path, current_code)
                    result.backup_paths.append(str(backup_path))

                target.parent.mkdir(parents=True, exist_ok=True)
                _write_text(target, change.fixed_code)

                written.append((target, current_code, backup_path))
                result.applied_files.append(change.file_path)

        except (OSError, ValidationError) as exc:
            # Restore files already written in this call.
            for target, previous_code, backup_path in reversed(written):
                restored = False
                try:
                    if previous_code is None:
                        target.unlink(missing_ok=True)
                    else:
                        _write_text(target, previous_code)
                    restored = True
                except OSError:
                    pass

                if restored and backup_path is not None:
                    try:
                        backup_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            result.applied_files.clear()
            result.backup_paths.clear()
            result.backup_path = None

            raise ValidationError(
                "Unable to write every file; already-written "
                f"changes were rolled back: {exc}"
            ) from exc

        result.applied = True
        result.status = "applied"
        result.message = "The fix was written to the project."

        if len(result.backup_paths) == 1:
            result.backup_path = result.backup_paths[0]

    except (ValidationError, OSError, ValueError) as exc:
        result.status = "error"
        result.message = str(exc)

    return result


# ---------------------------------------------------------
# PYTHON SYNTAX VALIDATION
# ---------------------------------------------------------

def _check_python_syntax(
    workspace: Path,
    relative_path: str,
) -> CheckResult:
    """Parse the proposed Python file without executing it."""

    start = time.monotonic()

    try:
        source = _read_text(workspace / relative_path)

        ast.parse(source, filename=relative_path)

        return CheckResult(
            name="python_syntax",
            status="passed",
            message="Python syntax is valid.",
            duration_seconds=time.monotonic() - start,
        )

    except SyntaxError as exc:
        return CheckResult(
            name="python_syntax",
            status="failed",
            message=(
                f"Syntax error at line {exc.lineno}, "
                f"column {exc.offset}: {exc.msg}"
            ),
            duration_seconds=time.monotonic() - start,
        )

    except (ValidationError, OSError, UnicodeError, ValueError) as exc:
        return CheckResult(
            name="python_syntax",
            status="error",
            message=f"Unable to inspect Python source: {exc}",
            duration_seconds=time.monotonic() - start,
        )


# ---------------------------------------------------------
# TEST EXECUTION
# ---------------------------------------------------------

def _run_command(
    command: Sequence[str],
    cwd: Path,
    timeout: int,
    name: str,
) -> CheckResult:
    """
    Run a configured validation command and capture its output.

    Commands are passed as argument lists instead of shell
    strings. This avoids shell interpretation of the command.

    Running code in a subprocess is not a security sandbox.
    """

    start = time.monotonic()

    try:
        completed = subprocess.run(
            list(command),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
        )

        duration = time.monotonic() - start

        if completed.returncode == 0:
            status = "passed"
            message = "Command completed successfully."
        else:
            status = "failed"
            message = (
                f"Command exited with code {completed.returncode}."
            )

        return CheckResult(
            name=name,
            status=status,
            message=message,
            duration_seconds=duration,
            exit_code=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )

    except subprocess.TimeoutExpired as exc:
        return CheckResult(
            name=name,
            status="error",
            message=f"Command exceeded the {timeout}-second timeout.",
            duration_seconds=time.monotonic() - start,
            stdout=_output_to_text(exc.stdout),
            stderr=_output_to_text(exc.stderr),
        )

    except OSError as exc:
        return CheckResult(
            name=name,
            status="error",
            message=f"Unable to start command: {exc}",
            duration_seconds=time.monotonic() - start,
        )


def _output_to_text(value: Any) -> str:
    """Normalize subprocess output to a string."""

    if value is None:
        return ""

    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")

    return str(value)


TEST_FILE_PATTERNS = (
    "test_*.py",
    "*_test.py",
)


def _has_python_tests(workspace: Path) -> bool:
    """
    Report whether the copied project contains Python tests.

    Test files are searched in the whole project, not only at the
    top level, so tests kept in package subfolders are still found.
    An empty tests/ directory without Python files does not count.
    """

    tests_dir = workspace / "tests"
    if tests_dir.is_dir() and any(
        path.is_file() and path.name != "__init__.py"
        for path in tests_dir.rglob("*.py")
    ):
        return True

    return any(
        path.is_file()
        for pattern in TEST_FILE_PATTERNS
        for path in workspace.rglob(pattern)
    )


def _pytest_available() -> bool:
    """Report whether pytest can be imported by this interpreter."""

    try:
        return importlib.util.find_spec("pytest") is not None
    except (ImportError, ValueError):
        return False


def _default_test_command(
    workspace: Path,
) -> Optional[list[str]]:
    """
    Return a default pytest command when the copied project
    contains Python test files anywhere in its tree.

    If pytest is not installed in the running interpreter,
    execution is reported as an error by validate_fix().
    """

    if not _has_python_tests(workspace):
        return None

    return [sys.executable, "-m", "pytest", "-q"]


def _evaluate_tests(
    workspace: Path,
    test_command: Optional[Sequence[str]],
    timeout: int,
) -> CheckResult:
    """Run the requested tests, or the detected suite, once."""

    if test_command is not None:
        return _run_command(
            command=test_command,
            cwd=workspace,
            timeout=timeout,
            name="tests",
        )

    command = _default_test_command(workspace)

    if command is None:
        return CheckResult(
            name="tests",
            status="inconclusive",
            message="No default test suite was detected.",
        )

    # A detected suite is only meaningful when pytest is actually
    # installed; report that as an error, not a test failure.
    if not _pytest_available():
        return CheckResult(
            name="tests",
            status="error",
            message=(
                "pytest is required to run the detected test suite but it "
                "is not installed in the validation interpreter "
                f"({sys.executable}). Install pytest or supply an "
                "explicit test_command."
            ),
        )

    test_result = _run_command(
        command=command,
        cwd=workspace,
        timeout=timeout,
        name="tests",
    )

    if test_result.exit_code == 5:
        test_result.status = "inconclusive"
        test_result.message = "Pytest collected no tests (exit code 5)."

    return test_result


# ---------------------------------------------------------
# PUBLIC VALIDATION FUNCTION
# ---------------------------------------------------------

def validate_fix(
    proposed_fix: Any,
    project_root: str | Path,
    test_command: Optional[Sequence[str]] = None,
    timeout: int = 120,
    run_tests: bool = True,
) -> ValidationResult:
    """
    Validate an AI-generated fix in a temporary project copy.

    A fix may change one file or several:

        Single file:
            {"file_path": "app.py", "fixed_code": "...",
             "original_code": "..."}

        Several files:
            {"files": [
                {"file_path": "app.py", "fixed_code": "...",
                 "original_code": "..."},
                {"file_path": "utils.py", "fixed_code": "...",
                 "original_code": "..."},
            ]}

        A list of per-file changes is also accepted.

    Args:
        proposed_fix:
            Dictionary, list, or compatible data model containing
            the fix.

        project_root:
            Root directory of the existing project.

        test_command:
            Optional command supplied as a list of arguments.
            Example: [sys.executable, "-m", "pytest", "-q"]

        timeout:
            Maximum duration for each test command, in seconds.

        run_tests:
            Whether to run the configured test suite.

    Returns:
        ValidationResult with individual checks and errors.
        file_paths lists every file in the fix; file_path is a
        display label. The test suite runs once for the whole fix,
        after every file has been applied to the copy.

    Notes:
        - The original project files are not intentionally modified.
        - Only complete file replacements are supported initially.
        - A temporary directory is not a security sandbox.
        - Dependencies and test configuration must be available
          in the validation environment.
    """

    start = time.monotonic()

    result = ValidationResult(file_path="", status="error")

    try:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValidationError("timeout must be a number.")

        if timeout <= 0:
            raise ValidationError(
                "timeout must be greater than zero."
            )

        if test_command is not None:
            if isinstance(test_command, (str, bytes)):
                raise ValidationError(
                    "test_command must be a sequence of arguments, "
                    "not a shell command string."
                )

            if not test_command:
                raise ValidationError("test_command cannot be empty.")

            if any(
                not isinstance(arg, (str, os.PathLike))
                for arg in test_command
            ):
                raise ValidationError(
                    "test_command entries must be strings or paths."
                )

        changes = _normalize_fix(proposed_fix)

        result.file_path = _fix_label(changes)
        result.file_paths = [change.file_path for change in changes]

        is_multi_file = len(changes) > 1
        root = _normalize_project_root(project_root)

        # Create the temporary directory outside the original project.
        with tempfile.TemporaryDirectory(
            prefix="reviewbot-validation-",
            ignore_cleanup_errors=True,
        ) as temporary_directory:

            workspace = Path(temporary_directory) / "project"

            _copy_project(root, workspace)

            for change in changes:
                try:
                    _apply_proposed_fix(
                        workspace=workspace,
                        file_path=change.file_path,
                        fixed_code=change.fixed_code,
                        original_code=change.original_code,
                    )
                except ValidationError as exc:
                    raise ValidationError(
                        _described(
                            change.file_path,
                            str(exc),
                            is_multi_file,
                        )
                    ) from exc

            # Check syntax of every proposed Python file before
            # running the test suite.
            syntax_failures: list[str] = []

            for change in changes:
                if not change.file_path.endswith(".py"):
                    continue

                syntax_result = _check_python_syntax(
                    workspace,
                    change.file_path,
                )

                if is_multi_file:
                    syntax_result.name = (
                        f"python_syntax:{change.file_path}"
                    )

                result.checks.append(syntax_result)

                if syntax_result.status != "passed":
                    syntax_failures.append(
                        _described(
                            change.file_path,
                            syntax_result.message,
                            is_multi_file,
                        )
                    )

            if syntax_failures:
                result.errors.extend(syntax_failures)
                result.status = "failed"
                return result

            if run_tests:
                test_check = _evaluate_tests(
                    workspace,
                    test_command,
                    timeout,
                )

                result.checks.append(test_check)

                if test_check.status == "failed":
                    details = (
                        test_check.stderr or test_check.stdout
                    ).strip()

                    result.errors.append(
                        test_check.message
                        + (f"\n{details}" if details else "")
                    )

                elif test_check.status == "error":
                    result.errors.append(test_check.message)

            if not result.checks:
                # Nothing could be checked, for example a fix that
                # touches no Python file with tests disabled.
                result.checks.append(
                    CheckResult(
                        name="checks",
                        status="inconclusive",
                        message="No applicable checks were run.",
                    )
                )

            statuses = [check.status for check in result.checks]

            if "failed" in statuses:
                result.status = "failed"
            elif "error" in statuses:
                result.status = "error"
            elif "inconclusive" in statuses:
                result.status = "inconclusive"
            else:
                result.status = "passed"

    except (
        ValidationError,
        OSError,
        shutil.Error,
        ValueError,
    ) as exc:
        result.status = "error"
        result.errors.append(str(exc))

    finally:
        result.duration_seconds = time.monotonic() - start

    return result


# ---------------------------------------------------------
# PUBLIC RETRY FUNCTION
# ---------------------------------------------------------

def validate_with_retry(
    proposed_fix: Any,
    project_root: str | Path,
    regenerate_fix: Callable[[Any, dict[str, Any]], Any],
    max_attempts: int = 3,
    test_command: Optional[Sequence[str]] = None,
    timeout: int = 120,
    run_tests: bool = True,
    retry_on: Sequence[str] = ("failed", "error"),
) -> RetryResult:
    """
    Validate a fix, asking the AI step for a new fix after a failure.

    Works with single-file and multi-file fixes.

    Args:
        proposed_fix:
            Initial fix, in a format accepted by validate_fix().

        project_root:
            Root directory of the existing project.

        regenerate_fix:
            Callback taking (previous_fix, failure_context) and
            returning a new fix. Return None to stop retrying.
            failure_context comes from ValidationResult.failure_context().

        max_attempts:
            Maximum number of validation attempts, including the first.

        test_command, timeout, run_tests:
            Passed through to validate_fix().

        retry_on:
            Validation statuses that trigger another attempt.
            "passed" and "inconclusive" always stop the loop.

    Returns:
        RetryResult holding the final ValidationResult, every attempt,
        and why the loop stopped: "passed", "inconclusive",
        "attempts_exhausted", "no_new_fix", "unchanged_fix", or
        "regeneration_error".

    The original project files are never modified by this function.
    """

    if not callable(regenerate_fix):
        raise ValidationError("regenerate_fix must be callable.")

    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
        raise ValidationError("max_attempts must be an integer.")

    if max_attempts < 1:
        raise ValidationError("max_attempts must be at least 1.")

    if isinstance(retry_on, (str, bytes)):
        raise ValidationError(
            "retry_on must be a sequence of statuses, not a string."
        )

    try:
        retry_statuses = {
            str(status).strip().lower()
            for status in retry_on
        }
    except TypeError as exc:
        raise ValidationError(
            "retry_on must be a sequence of statuses."
        ) from exc

    retry_statuses -= {"passed", "inconclusive"}

    current_fix = proposed_fix
    attempts: list[ValidationResult] = []
    final_result = ValidationResult(file_path="", status="error")
    stopped_reason = "attempts_exhausted"

    for attempt in range(1, max_attempts + 1):
        final_result = validate_fix(
            current_fix,
            project_root,
            test_command=test_command,
            timeout=timeout,
            run_tests=run_tests,
        )

        attempts.append(final_result)

        if final_result.status not in retry_statuses:
            stopped_reason = final_result.status
            break

        if attempt >= max_attempts:
            stopped_reason = "attempts_exhausted"
            break

        context = final_result.failure_context()
        context["attempt"] = attempt
        context["max_attempts"] = max_attempts

        try:
            new_fix = regenerate_fix(current_fix, context)
        # The AI callback is external code; a failure there must not
        # destroy the validation result.
        except Exception as exc:
            final_result.errors.append(
                f"Fix regeneration failed on attempt {attempt}: {exc}"
            )
            stopped_reason = "regeneration_error"
            break

        if new_fix is None:
            stopped_reason = "no_new_fix"
            break

        # Re-validating an identical fix cannot change the outcome and
        # costs a full project copy plus test run.
        new_signature = _fix_signature(new_fix)

        if new_signature is not None and new_signature == _fix_signature(
            current_fix
        ):
            stopped_reason = "unchanged_fix"
            break

        current_fix = new_fix

    return RetryResult(
        final=final_result,
        attempts=attempts,
        max_attempts=max_attempts,
        stopped_reason=stopped_reason,
        final_fix=current_fix,
    )
