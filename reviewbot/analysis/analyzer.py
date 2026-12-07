"""ReviewBot Code Analysis Engine.

Integrates Ruff, Pylint, and Bandit to analyze Python files, returning
normalized findings in a consistent dictionary structure.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

logger = logging.getLogger(__name__)


def _normalize_severity(tool: str, raw_severity: str | None) -> str:
    """Normalize tool-specific severity into a standard string: 'high', 'medium', or 'low'."""
    raw = (raw_severity or "").strip().lower()
    if tool == "bandit":
        if raw in ("high", "medium", "low"):
            return raw
        return "low"
    if tool == "pylint":
        if raw in ("fatal", "error"):
            return "high"
        if raw == "warning":
            return "medium"
        if raw in ("convention", "refactor"):
            return "low"
        return "low"
    if tool == "ruff":
        if raw in ("fatal", "error"):
            return "high"
        if raw == "warning":
            return "medium"
        return "low"

    if raw in ("critical", "fatal", "error", "high"):
        return "high"
    if raw in ("warning", "warn", "medium"):
        return "medium"
    return "low"


def _resolve_tool(tool_name: str) -> list[str] | None:
    """Find the executable command for an analysis tool."""
    # 1. System PATH
    which_path = shutil.which(tool_name)
    if which_path:
        return [which_path]

    # 2. Virtual environment bin
    venv_bin = Path(sys.prefix) / "bin" / tool_name
    if venv_bin.is_file() and os.access(venv_bin, os.X_OK):
        return [str(venv_bin)]

    # 3. Local project .venv directories
    candidates = [
        Path.cwd() / ".venv" / "bin" / tool_name,
        Path(__file__).resolve().parent.parent / ".venv" / "bin" / tool_name,
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate)]

    # 4. python -m <tool>
    try:
        spec = importlib.util.find_spec(tool_name)
        if spec is not None:
            return [sys.executable, "-m", tool_name]
    except (ImportError, ValueError, AttributeError):
        pass

    return None


def _run_ruff(file_path: str, timeout: float) -> list[dict[str, Any]]:
    """Run Ruff linter on a file and return normalized findings."""
    tool_cmd = _resolve_tool("ruff")
    if not tool_cmd:
        logger.warning("Ruff tool not found")
        return [
            {
                "tool": "ruff",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": "Tool 'ruff' is not installed or not found on PATH.",
                "code": "MISSING_TOOL",
            }
        ]

    cmd = list(tool_cmd) + ["check", "--output-format=json", file_path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        logger.error("Ruff timed out on %s", file_path)
        return [
            {
                "tool": "ruff",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Tool 'ruff' timed out after {timeout} seconds.",
                "code": "TIMEOUT",
            }
        ]
    except Exception as exc:
        logger.error("Ruff execution error: %s", exc)
        return [
            {
                "tool": "ruff",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Tool 'ruff' execution failed: {exc}",
                "code": "EXECUTION_ERROR",
            }
        ]

    stdout = proc.stdout.strip()
    if not stdout:
        if proc.returncode != 0:
            err_msg = proc.stderr.strip() or f"Ruff failed with exit code {proc.returncode}"
            return [
                {
                    "tool": "ruff",
                    "file": file_path,
                    "line": None,
                    "severity": "high",
                    "message": err_msg,
                    "code": "EXECUTION_ERROR",
                }
            ]
        return []

    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, ValueError) as exc:
        sample = stdout.replace("\n", " ")[:100]
        return [
            {
                "tool": "ruff",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Failed to parse ruff output as JSON: {exc}. Output was: {sample}",
                "code": "MALFORMED_OUTPUT",
            }
        ]

    findings: list[dict[str, Any]] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            loc = item.get("location") or {}
            findings.append(
                {
                    "tool": "ruff",
                    "file": item.get("filename") or file_path,
                    "line": loc.get("row"),
                    "severity": _normalize_severity("ruff", item.get("severity")),
                    "message": item.get("message", "Ruff lint issue"),
                    "code": str(item.get("code") or item.get("name") or "ruff-issue"),
                }
            )
    return findings


def _run_pylint(file_path: str, timeout: float) -> list[dict[str, Any]]:
    """Run Pylint analyzer on a file and return normalized findings."""
    tool_cmd = _resolve_tool("pylint")
    if not tool_cmd:
        logger.warning("Pylint tool not found")
        return [
            {
                "tool": "pylint",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": "Tool 'pylint' is not installed or not found on PATH.",
                "code": "MISSING_TOOL",
            }
        ]

    cmd = list(tool_cmd) + ["--score=n", "-f", "json", file_path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        logger.error("Pylint timed out on %s", file_path)
        return [
            {
                "tool": "pylint",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Tool 'pylint' timed out after {timeout} seconds.",
                "code": "TIMEOUT",
            }
        ]
    except Exception as exc:
        logger.error("Pylint execution error: %s", exc)
        return [
            {
                "tool": "pylint",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Tool 'pylint' execution failed: {exc}",
                "code": "EXECUTION_ERROR",
            }
        ]

    stdout = proc.stdout.strip()
    if not stdout:
        if proc.returncode != 0:
            err_msg = proc.stderr.strip() or f"Pylint failed with exit code {proc.returncode}"
            return [
                {
                    "tool": "pylint",
                    "file": file_path,
                    "line": None,
                    "severity": "high",
                    "message": err_msg,
                    "code": "EXECUTION_ERROR",
                }
            ]
        return []

    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, ValueError) as exc:
        sample = stdout.replace("\n", " ")[:100]
        return [
            {
                "tool": "pylint",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Failed to parse pylint output as JSON: {exc}. Output was: {sample}",
                "code": "MALFORMED_OUTPUT",
            }
        ]

    findings: list[dict[str, Any]] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            findings.append(
                {
                    "tool": "pylint",
                    "file": item.get("path") or file_path,
                    "line": item.get("line"),
                    "severity": _normalize_severity("pylint", item.get("type")),
                    "message": item.get("message", "Pylint issue"),
                    "code": str(item.get("message-id") or item.get("symbol") or "pylint-issue"),
                }
            )
    return findings


def _run_bandit(file_path: str, timeout: float) -> list[dict[str, Any]]:
    """Run Bandit security scanner on a file and return normalized findings."""
    tool_cmd = _resolve_tool("bandit")
    if not tool_cmd:
        logger.warning("Bandit tool not found")
        return [
            {
                "tool": "bandit",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": "Tool 'bandit' is not installed or not found on PATH.",
                "code": "MISSING_TOOL",
            }
        ]

    cmd = list(tool_cmd) + ["-q", "-f", "json", file_path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        logger.error("Bandit timed out on %s", file_path)
        return [
            {
                "tool": "bandit",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Tool 'bandit' timed out after {timeout} seconds.",
                "code": "TIMEOUT",
            }
        ]
    except Exception as exc:
        logger.error("Bandit execution error: %s", exc)
        return [
            {
                "tool": "bandit",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Tool 'bandit' execution failed: {exc}",
                "code": "EXECUTION_ERROR",
            }
        ]

    stdout = proc.stdout.strip()
    if not stdout:
        if proc.returncode != 0:
            err_msg = proc.stderr.strip() or f"Bandit failed with exit code {proc.returncode}"
            return [
                {
                    "tool": "bandit",
                    "file": file_path,
                    "line": None,
                    "severity": "high",
                    "message": err_msg,
                    "code": "EXECUTION_ERROR",
                }
            ]
        return []

    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, ValueError) as exc:
        sample = stdout.replace("\n", " ")[:100]
        return [
            {
                "tool": "bandit",
                "file": file_path,
                "line": None,
                "severity": "high",
                "message": f"Failed to parse bandit output as JSON: {exc}. Output was: {sample}",
                "code": "MALFORMED_OUTPUT",
            }
        ]

    findings: list[dict[str, Any]] = []
    if isinstance(data, dict):
        for item in data.get("results", []):
            if not isinstance(item, dict):
                continue
            findings.append(
                {
                    "tool": "bandit",
                    "file": item.get("filename") or file_path,
                    "line": item.get("line_number"),
                    "severity": _normalize_severity("bandit", item.get("issue_severity")),
                    "message": item.get("issue_text", "Bandit security finding"),
                    "code": str(item.get("test_id") or item.get("test_name") or "bandit-issue"),
                }
            )

        for err in data.get("errors", []):
            if not isinstance(err, dict):
                continue
            findings.append(
                {
                    "tool": "bandit",
                    "file": err.get("filename") or file_path,
                    "line": None,
                    "severity": "high",
                    "message": f"Bandit AST parsing error: {err.get('reason', 'Unknown error')}",
                    "code": "SYNTAX_ERROR",
                }
            )
    return findings


def analyze_code(files: list[str], timeout: float = 30.0) -> list[dict[str, Any]]:
    """Analyze Python files with Ruff, Pylint, and Bandit.

    Args:
        files: List of file paths to analyze.
        timeout: Subprocess execution timeout in seconds per tool (default: 30.0s).

    Returns:
        List of findings, where each finding is a dictionary containing:
        - 'tool': tool name ('ruff', 'pylint', 'bandit', or 'analyzer')
        - 'file': path to the analyzed file
        - 'line': line number (int) or None
        - 'severity': 'high', 'medium', or 'low'
        - 'message': finding message or error description
        - 'code': rule ID or error code
    """
    if isinstance(files, str):
        files = [files]

    all_findings: list[dict[str, Any]] = []

    for file_path in files:
        target = str(file_path)
        if not os.path.exists(target):
            all_findings.append(
                {
                    "tool": "analyzer",
                    "file": target,
                    "line": None,
                    "severity": "high",
                    "message": f"File not found: {target}",
                    "code": "FILE_NOT_FOUND",
                }
            )
            continue

        if os.path.isdir(target):
            all_findings.append(
                {
                    "tool": "analyzer",
                    "file": target,
                    "line": None,
                    "severity": "high",
                    "message": f"Target path is a directory, not a file: {target}",
                    "code": "INVALID_PATH",
                }
            )
            continue

        # Execute analyzers
        all_findings.extend(_run_ruff(target, timeout=timeout))
        all_findings.extend(_run_pylint(target, timeout=timeout))
        all_findings.extend(_run_bandit(target, timeout=timeout))

    return all_findings
