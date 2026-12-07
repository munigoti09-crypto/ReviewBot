"""Tests for reviewbot.analyzer public interface and error handling."""

from pathlib import Path
import subprocess
from unittest.mock import MagicMock, patch

import pytest
from reviewbot.analysis.analyzer import analyze_code

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "test_samples"
CLEAN_SAMPLE = str(SAMPLES_DIR / "clean_code.py")
LINT_SAMPLE = str(SAMPLES_DIR / "lint_errors.py")
QUALITY_SAMPLE = str(SAMPLES_DIR / "quality_issues.py")
SECURITY_SAMPLE = str(SAMPLES_DIR / "security_issues.py")
SYNTAX_SAMPLE = str(SAMPLES_DIR / "syntax_error.py")

REQUIRED_KEYS = {"tool", "file", "line", "severity", "message", "code"}


def _assert_finding_schema(finding: dict) -> None:
    """Helper to verify every finding matches the required 6 keys and types."""
    assert isinstance(finding, dict)
    for key in REQUIRED_KEYS:
        assert key in finding, f"Missing key '{key}' in finding: {finding}"

    assert isinstance(finding["tool"], str) and finding["tool"], "tool must be non-empty string"
    assert isinstance(finding["file"], str) and finding["file"], "file must be non-empty string"
    assert finding["line"] is None or isinstance(finding["line"], int), "line must be int or None"
    assert isinstance(finding["severity"], str) and finding["severity"], "severity must be non-empty string"
    assert isinstance(finding["message"], str) and finding["message"], "message must be non-empty string"
    assert isinstance(finding["code"], str) and finding["code"], "code must be non-empty string"


def test_public_interface_returns_list_of_dicts():
    """Verify analyze_code(files) returns list[dict]."""
    result = analyze_code([CLEAN_SAMPLE])
    assert isinstance(result, list)
    for f in result:
        _assert_finding_schema(f)


def test_public_interface_accepts_single_string():
    """Verify analyze_code accepts a single file string path."""
    result = analyze_code(CLEAN_SAMPLE)
    assert isinstance(result, list)


def test_finding_structure_on_lint_errors():
    """Verify finding schema on file with lint errors."""
    findings = analyze_code([LINT_SAMPLE])
    assert len(findings) > 0
    for f in findings:
        _assert_finding_schema(f)

    ruff_findings = [f for f in findings if f["tool"] == "ruff"]
    assert len(ruff_findings) > 0
    # Ruff should detect unused imports like F401 or import sorting I001
    assert any("F401" in f["code"] or "I001" in f["code"] for f in ruff_findings)


def test_finding_structure_on_quality_issues():
    """Verify finding schema on file with code quality issues."""
    findings = analyze_code([QUALITY_SAMPLE])
    assert len(findings) > 0
    for f in findings:
        _assert_finding_schema(f)

    pylint_findings = [f for f in findings if f["tool"] == "pylint"]
    assert len(pylint_findings) > 0
    # Pylint should flag docstring or naming issues
    assert any("C0114" in f["code"] or "C0103" in f["code"] or "docstring" in f["message"].lower() for f in pylint_findings)


def test_finding_structure_on_security_issues():
    """Verify finding schema on file with security vulnerabilities."""
    findings = analyze_code([SECURITY_SAMPLE])
    assert len(findings) > 0
    for f in findings:
        _assert_finding_schema(f)

    bandit_findings = [f for f in findings if f["tool"] == "bandit"]
    assert len(bandit_findings) >= 2
    # Bandit should catch hardcoded password (B105) and eval (B307)
    codes = [f["code"] for f in bandit_findings]
    assert any("B105" in c for c in codes)
    assert any("B307" in c for c in codes)


def test_syntax_error_file_handling():
    """Verify broken syntax files produce findings without crashing."""
    findings = analyze_code([SYNTAX_SAMPLE])
    assert len(findings) > 0
    for f in findings:
        _assert_finding_schema(f)
    assert any("syntax" in f["code"].lower() or "syntax" in f["message"].lower() for f in findings)


def test_multiple_files_analysis():
    """Verify analyze_code processes multiple files."""
    findings = analyze_code([LINT_SAMPLE, SECURITY_SAMPLE])
    files_analyzed = {f["file"] for f in findings}
    assert LINT_SAMPLE in files_analyzed
    assert SECURITY_SAMPLE in files_analyzed


def test_missing_tool_does_not_silently_report_clean():
    """Verify missing tool is reported as an error finding, not silently skipped."""
    with patch("reviewbot.analysis.analyzer._resolve_tool", side_effect=lambda name: None if name == "bandit" else ["fake"]):
        findings = analyze_code([CLEAN_SAMPLE])
        assert len(findings) > 0
        bandit_errors = [f for f in findings if f["tool"] == "bandit"]
        assert len(bandit_errors) == 1
        f = bandit_errors[0]
        _assert_finding_schema(f)
        assert f["code"] == "MISSING_TOOL"
        assert "not installed" in f["message"].lower()


def test_timeout_does_not_silently_report_clean():
    """Verify tool timeout is reported as an error finding."""
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="ruff", timeout=0.1)):
        findings = analyze_code([CLEAN_SAMPLE])
        assert len(findings) > 0
        timeout_findings = [f for f in findings if f["code"] == "TIMEOUT"]
        assert len(timeout_findings) > 0
        for f in timeout_findings:
            _assert_finding_schema(f)
            assert "timed out" in f["message"].lower()


def test_malformed_output_does_not_silently_report_clean():
    """Verify malformed non-JSON tool output is reported as an error finding."""
    mock_proc = MagicMock()
    mock_proc.stdout = "FATAL ERROR: unexpected crash dump without json"
    mock_proc.stderr = ""
    mock_proc.returncode = 0

    with patch("subprocess.run", return_value=mock_proc):
        findings = analyze_code([CLEAN_SAMPLE])
        assert len(findings) > 0
        malformed = [f for f in findings if f["code"] == "MALFORMED_OUTPUT"]
        assert len(malformed) > 0
        for f in malformed:
            _assert_finding_schema(f)
            assert "failed to parse" in f["message"].lower()


def test_execution_failure_does_not_silently_report_clean():
    """Verify tool execution crash (OSError) is captured as an error finding."""
    with patch("subprocess.run", side_effect=OSError("Exec format error")):
        findings = analyze_code([CLEAN_SAMPLE])
        assert len(findings) > 0
        exec_errors = [f for f in findings if f["code"] == "EXECUTION_ERROR"]
        assert len(exec_errors) > 0
        for f in exec_errors:
            _assert_finding_schema(f)
            assert "execution failed" in f["message"].lower()


def test_partial_analyzer_failure_preserves_other_findings():
    """Verify partial failure in one tool preserves valid findings from others."""
    # Let Ruff run normally on LINT_SAMPLE, but simulate Bandit timeout
    real_subprocess_run = subprocess.run

    def selective_run(cmd, *args, **kwargs):
        cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        if "bandit" in cmd_str:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=1.0)
        return real_subprocess_run(cmd, *args, **kwargs)

    with patch("subprocess.run", side_effect=selective_run):
        findings = analyze_code([LINT_SAMPLE])

        # We must see Ruff findings AND the Bandit timeout finding
        ruff_findings = [f for f in findings if f["tool"] == "ruff"]
        bandit_timeouts = [f for f in findings if f["tool"] == "bandit" and f["code"] == "TIMEOUT"]

        assert len(ruff_findings) > 0
        assert len(bandit_timeouts) == 1
        for f in findings:
            _assert_finding_schema(f)


def test_nonexistent_file_reported_as_error():
    """Verify missing file is reported as an error finding, not silently clean."""
    missing_path = "non_existent_file_98765.py"
    findings = analyze_code([missing_path])
    assert len(findings) == 1
    f = findings[0]
    _assert_finding_schema(f)
    assert f["code"] == "FILE_NOT_FOUND"
    assert missing_path in f["file"]


def test_directory_path_reported_as_error():
    """Verify passing a directory is reported as an error finding."""
    dir_path = str(SAMPLES_DIR)
    findings = analyze_code([dir_path])
    assert len(findings) == 1
    f = findings[0]
    _assert_finding_schema(f)
    assert f["code"] == "INVALID_PATH"


# ---------------------------------------------------------------------------
# Specific Error-Handling Scenario Tests
# ---------------------------------------------------------------------------


def test_scenario_1_missing_analyzer_executable_ruff():
    """Scenario 1: Missing analyzer executable.
    Simulate Ruff being unavailable while Pylint and Bandit remain available.
    Verify failure is clearly reported and not a clean scan.
    Verify findings from Pylint and Bandit are preserved.
    """
    from reviewbot.analysis.analyzer import _resolve_tool as real_resolve_tool

    def mock_resolve(tool_name: str):
        if tool_name == "ruff":
            return None
        return real_resolve_tool(tool_name)

    with patch("reviewbot.analysis.analyzer._resolve_tool", side_effect=mock_resolve):
        findings = analyze_code([SECURITY_SAMPLE])

        # 1. Verify failure is clearly reported and not treated as a clean scan
        assert len(findings) > 0, "Scan must not be silently clean when Ruff is missing"
        ruff_findings = [f for f in findings if f["tool"] == "ruff"]
        assert len(ruff_findings) == 1
        ruff_err = ruff_findings[0]
        _assert_finding_schema(ruff_err)
        assert ruff_err["code"] == "MISSING_TOOL"
        assert "not installed or not found on path" in ruff_err["message"].lower()

        # 2. Verify findings from the other two tools (Pylint and Bandit) are preserved
        pylint_findings = [f for f in findings if f["tool"] == "pylint"]
        bandit_findings = [f for f in findings if f["tool"] == "bandit"]
        assert len(pylint_findings) > 0, "Pylint findings should be retained"
        assert len(bandit_findings) > 0, "Bandit findings should be retained"

        # Verify every single finding adheres to schema
        for f in findings:
            _assert_finding_schema(f)


def test_scenario_2_nonexistent_input_file():
    """Scenario 2: Nonexistent input file.
    Call analyze_code() with a Python file path that does not exist.
    Verify error is handled clearly and not reported as a successful clean scan.
    """
    nonexistent_file = "non_existent_module_foo_bar_9999.py"
    findings = analyze_code([nonexistent_file])

    # 1. Verify not a successful clean scan
    assert len(findings) == 1, "Must not return zero findings for a missing file"

    # 2. Verify error is clearly reported
    err = findings[0]
    _assert_finding_schema(err)
    assert err["code"] == "FILE_NOT_FOUND"
    assert "file not found" in err["message"].lower()
    assert nonexistent_file in err["file"]
    assert err["severity"] == "high"


def test_scenario_3_partial_analyzer_failure():
    """Scenario 3: Partial analyzer failure.
    Simulate one analyzer failing (e.g. Pylint crashes) while the other two return valid findings.
    Verify successful findings are retained and the failed analyzer's error is visible.
    """
    real_run = subprocess.run

    def mock_subprocess_run(cmd, *args, **kwargs):
        cmd_str = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
        if "pylint" in cmd_str:
            raise OSError("Simulated Pylint execution crash / broken pipe")
        return real_run(cmd, *args, **kwargs)

    with patch("subprocess.run", side_effect=mock_subprocess_run):
        findings = analyze_code([SECURITY_SAMPLE])

        # 1. Verify not empty
        assert len(findings) > 0

        # 2. Verify failed analyzer status/error is clearly visible
        pylint_findings = [f for f in findings if f["tool"] == "pylint"]
        assert len(pylint_findings) == 1
        pylint_err = pylint_findings[0]
        _assert_finding_schema(pylint_err)
        assert pylint_err["code"] == "EXECUTION_ERROR"
        assert "execution failed" in pylint_err["message"].lower()

        # 3. Verify other two analyzers retained their valid findings
        bandit_findings = [f for f in findings if f["tool"] == "bandit"]
        assert len(bandit_findings) > 0, "Bandit findings must be retained"
        # Bandit detects hardcoded password or eval in SECURITY_SAMPLE
        assert any("B105" in f["code"] or "B307" in f["code"] for f in bandit_findings)

        for f in findings:
            _assert_finding_schema(f)


def test_scenario_4a_malformed_analyzer_output():
    """Scenario 4a: Malformed analyzer output.
    Simulate invalid JSON returned from an analyzer.
    Verify it is not silently interpreted as zero findings.
    """
    real_run = subprocess.run

    def mock_subprocess_run(cmd, *args, **kwargs):
        cmd_str = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
        if "bandit" in cmd_str:
            mock_proc = MagicMock()
            mock_proc.stdout = "{ 'invalid_json': true, unquoted_key: None } !!!"
            mock_proc.stderr = ""
            mock_proc.returncode = 0
            return mock_proc
        return real_run(cmd, *args, **kwargs)

    with patch("subprocess.run", side_effect=mock_subprocess_run):
        findings = analyze_code([CLEAN_SAMPLE])

        # Must not be silently interpreted as zero findings
        assert len(findings) > 0
        bandit_errors = [f for f in findings if f["tool"] == "bandit"]
        assert len(bandit_errors) == 1
        err = bandit_errors[0]
        _assert_finding_schema(err)
        assert err["code"] == "MALFORMED_OUTPUT"
        assert "failed to parse" in err["message"].lower()


def test_scenario_4b_subprocess_timeout():
    """Scenario 4b: Subprocess timeout.
    Simulate a subprocess timeout from an analyzer.
    Verify it is not silently interpreted as zero findings.
    """
    real_run = subprocess.run

    def mock_subprocess_run(cmd, *args, **kwargs):
        cmd_str = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
        if "ruff" in cmd_str:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=2.5)
        return real_run(cmd, *args, **kwargs)

    with patch("subprocess.run", side_effect=mock_subprocess_run):
        findings = analyze_code([CLEAN_SAMPLE], timeout=2.5)

        # Must not be silently interpreted as zero findings
        assert len(findings) > 0
        ruff_timeouts = [f for f in findings if f["tool"] == "ruff"]
        assert len(ruff_timeouts) == 1
        err = ruff_timeouts[0]
        _assert_finding_schema(err)
        assert err["code"] == "TIMEOUT"
        assert "timed out after 2.5 seconds" in err["message"].lower()

