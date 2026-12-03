# ReviewBot — Code Analysis Engine (Work 2)

A straightforward, lightweight, and resilient static code analysis engine for the ReviewBot CLI project. It integrates **Ruff**, **Pylint**, and **Bandit** to analyze Python files and returns normalized findings in a consistent dictionary structure.

---

## Folder Structure

```
Code_Analysis/
├── reviewbot/
│   ├── __init__.py          # Package initialization, exports analyze_code
│   └── analyzer.py          # Main implementation (Ruff, Pylint, Bandit integration)
├── samples/
│   ├── clean_code.py        # Clean, PEP 8 compliant sample
│   ├── lint_errors.py       # Sample with unused imports and formatting issues
│   ├── quality_issues.py    # Sample with missing docstrings and convention issues
│   ├── security_issues.py   # Sample with hardcoded passwords, eval, and shell=True
│   └── syntax_error.py      # Sample with invalid Python syntax
├── tests/
│   ├── __init__.py
│   └── test_analyzer.py     # Unit and integration tests for analyze_code and error handling
├── requirements.txt         # Tool dependencies (ruff, pylint, bandit, pytest)
└── README.md                # Usage documentation
```

---

## Installation & Setup

1. **Create and activate a virtual environment:**

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate  # macOS / Linux
   # .venv\Scripts\activate   # Windows
   ```

2. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

---

## Public Interface

### `analyze_code(files: list[str], timeout: float = 30.0) -> list[dict]`

The main entry point is `analyze_code`, exported from `reviewbot.analyzer` (or `reviewbot`).

```python
from reviewbot.analyzer import analyze_code

findings = analyze_code(["samples/security_issues.py", "samples/lint_errors.py"])

for finding in findings:
    print(f"[{finding['tool']}] {finding['file']}:{finding['line']} - "
          f"({finding['severity']}) {finding['code']}: {finding['message']}")
```

### Finding Structure

Each finding is a standard Python dictionary containing exactly the following required fields:

| Field | Type | Description |
|---|---|---|
| `tool` | `str` | Name of the tool (`"ruff"`, `"pylint"`, `"bandit"`, or `"analyzer"`). |
| `file` | `str` | Path to the analyzed file. |
| `line` | `int` \| `None` | 1-based line number (or `None` for file-level issues/errors). |
| `severity` | `str` | Normalized severity level (`"high"`, `"medium"`, or `"low"`). |
| `message` | `str` | Description of the issue or error. |
| `code` | `str` | Rule ID (e.g. `"F401"`, `"C0114"`, `"B105"`) or error indicator. |

**Example Finding:**

```python
{
    "tool": "bandit",
    "file": "samples/security_issues.py",
    "line": 8,
    "severity": "low",
    "message": "Possible hardcoded password: 'super_secret_master_password_999'",
    "code": "B105"
}
```

---

## Error Handling & Resilience

The engine does **not** silently swallow errors or report a clean scan when an issue occurs:

- **Missing Tools**: If a tool is not installed or not found on PATH, an error finding with `code="MISSING_TOOL"` is returned.
- **Timeouts**: If a tool hangs or exceeds the timeout duration, an error finding with `code="TIMEOUT"` is returned.
- **Malformed Output**: If a tool outputs corrupt or non-JSON data, an error finding with `code="MALFORMED_OUTPUT"` is returned.
- **Execution Errors**: If a tool crashes or process execution fails, an error finding with `code="EXECUTION_ERROR"` is returned.
- **Missing / Invalid Files**: Non-existent files or directories return an error finding with `code="FILE_NOT_FOUND"` or `"INVALID_PATH"`.
- **Partial Failures**: If one analyzer fails while others succeed, all valid findings are preserved alongside the error finding.

---

## Running Tests

Run the test suite with `pytest`:

```bash
./.venv/bin/pytest -v tests/test_analyzer.py
```
