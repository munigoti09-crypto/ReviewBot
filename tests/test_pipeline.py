"""Integration tests for the central ReviewBot pipeline."""

import json
from pathlib import Path
from unittest.mock import patch

from reviewbot.core.pipeline import run_pipeline


def test_pipeline_clean_project(tmp_path: Path):
    app = tmp_path / "app.py"
    app.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")

    with patch("reviewbot.core.pipeline.analyze_code", return_value=[]):
        res = run_pipeline(
            repo_path=str(tmp_path),
            files=["app.py"],
            source_files={"app.py": app.read_text(encoding="utf-8")},
            output_format="json",
            run_tests=False,
        )

    assert res["summary"]["total_issues"] == 0
    assert res["summary"]["fixes_validated"] == 0
    parsed = json.loads(res["report"])
    assert parsed["summary"]["files_reviewed"] == 1


def test_pipeline_fix_and_retry_loop(tmp_path: Path):
    original = "import os\nx = 1\n"
    app = tmp_path / "app.py"
    with open(app, "w", encoding="utf-8", newline="") as f:
        f.write(original)

    fake_issues = [
        {
            "tool": "ruff",
            "file": str(app),
            "line": 1,
            "severity": "medium",
            "message": "`os` imported but unused",
            "code": "F401",
        }
    ]

    # First attempt has invalid Python syntax; second attempt fixes it cleanly.
    attempt_1_fix = [
        {
            "file": "app.py",
            "issue_codes": ["F401"],
            "explanation": "Bad syntax attempt",
            "original_code": original,
            "fixed_code": "def broken(:\n",
            "patch": "",
            "status": "proposed",
        }
    ]
    attempt_2_fix = [
        {
            "file": "app.py",
            "issue_codes": ["F401"],
            "explanation": "Removed unused import os",
            "original_code": original,
            "fixed_code": "x = 1\n",
            "patch": "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1 @@\n-import os\n x = 1\n",
            "status": "proposed",
        }
    ]

    with (
        patch("reviewbot.core.pipeline.analyze_code", return_value=fake_issues),
        patch(
            "reviewbot.core.pipeline.generate_fix",
            side_effect=[attempt_1_fix, attempt_2_fix],
        ) as mock_gen,
    ):
        res = run_pipeline(
            repo_path=str(tmp_path),
            files=["app.py"],
            source_files={"app.py": original},
            max_retries=2,
            output_format="text",
            run_tests=False,
        )

    assert mock_gen.call_count == 2
    # Second call should include validation feedback from the first failed attempt
    assert mock_gen.call_args_list[1].kwargs["feedback"] is not None
    assert res["summary"]["total_issues"] == 1
    assert res["summary"]["fixes_validated"] == 1
    assert res["summary"]["fixes_failed"] == 0
    # Original file must remain untouched
    assert app.read_text(encoding="utf-8") == original


def test_pipeline_respects_max_retries_bound(tmp_path: Path):
    original = "import os\nx = 1\n"
    app = tmp_path / "app.py"
    with open(app, "w", encoding="utf-8", newline="") as f:
        f.write(original)

    fake_issues = [
        {
            "tool": "ruff",
            "file": str(app),
            "line": 1,
            "severity": "medium",
            "message": "unused import",
            "code": "F401",
        }
    ]
    bad_fix = [
        {
            "file": "app.py",
            "issue_codes": ["F401"],
            "explanation": "Broken syntax",
            "original_code": original,
            "fixed_code": "def still_broken(:\n",
            "patch": "",
            "status": "proposed",
        }
    ]

    with (
        patch("reviewbot.core.pipeline.analyze_code", return_value=fake_issues),
        patch("reviewbot.core.pipeline.generate_fix", return_value=bad_fix) as mock_gen,
    ):
        res = run_pipeline(
            repo_path=str(tmp_path),
            files=["app.py"],
            source_files={"app.py": original},
            max_retries=2,
            run_tests=False,
        )

    # 1 initial attempt + 2 retries = 3 calls
    assert mock_gen.call_count == 3
    assert res["summary"]["fixes_failed"] == 1
    assert res["summary"]["fixes_validated"] == 0
