import json
import sys
import tempfile
import unittest
from pathlib import Path

from reviewbot.validation import report_generator as reporter, validator


def write_exact(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def read_exact(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


class TestValidatorAndReporter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write_exact(self.root / "app.py", "def add(a, b):\r\n    return a - b\r\n")
        write_exact(self.root / "helper.py", "VALUE = 1\n")
        write_exact(
            self.root / "test_app.py",
            "import unittest\n"
            "from app import add\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_validate_fix_single_file_pass_with_unittest(self):
        orig = read_exact(self.root / "app.py")
        fix = {
            "file_path": "app.py",
            "original_code": orig,
            "fixed_code": "def add(a, b):\r\n    return a + b\r\n",
        }
        res = validator.validate_fix(
            fix,
            self.root,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(res.status, "passed")
        self.assertEqual(res.checks_passed, 2)
        self.assertEqual(res.checks_failed, 0)
        self.assertEqual(read_exact(self.root / "app.py"), orig)

    def test_validate_fix_work3_contract_with_file_key_and_failed_status(self):
        orig = read_exact(self.root / "app.py")
        work3_fix = {
            "file": "app.py",
            "issue_codes": ["E001"],
            "explanation": "Use addition instead of subtraction.",
            "original_code": orig,
            "fixed_code": "def add(a, b):\r\n    return a + b\r\n",
            "status": "proposed",
        }
        res = validator.validate_fix(
            work3_fix,
            self.root,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(res.status, "passed")

        failed_work3_fix = {
            "file": "app.py",
            "original_code": orig,
            "fixed_code": "",
            "explanation": "LLM error",
            "status": "failed",
        }
        failed_res = validator.validate_fix(failed_work3_fix, self.root, run_tests=False)
        self.assertEqual(failed_res.status, "error")
        self.assertIn("LLM error", failed_res.errors[0])

    def test_validate_fix_new_empty_file_with_empty_original(self):
        fix = {"file_path": "pkg/__init__.py", "original_code": "", "fixed_code": ""}
        res = validator.validate_fix(fix, self.root, run_tests=False)
        self.assertEqual(res.status, "passed")

        applied = validator.apply_fix(fix, self.root, confirm=lambda d: True)
        self.assertTrue(applied.applied)
        self.assertEqual(applied.status, "applied")
        self.assertEqual(read_exact(self.root / "pkg/__init__.py"), "")

    def test_apply_fix_line_ending_only_change(self):
        orig = read_exact(self.root / "app.py")
        lf_code = orig.replace("\r\n", "\n")
        fix = {"file_path": "app.py", "original_code": orig, "fixed_code": lf_code}

        preview = validator.apply_fix(fix, self.root, dry_run=True)
        self.assertEqual(preview.status, "previewed")
        self.assertTrue(bool(preview.diff))

        applied = validator.apply_fix(fix, self.root, confirm=lambda d: True)
        self.assertTrue(applied.applied)
        self.assertEqual(read_exact(self.root / "app.py"), lf_code)

    def test_validate_fix_syntax_error(self):
        fix = {"file_path": "app.py", "fixed_code": "def broken(:\n"}
        res = validator.validate_fix(fix, self.root, run_tests=False)
        self.assertEqual(res.status, "failed")
        self.assertEqual(res.checks[0].name, "python_syntax")
        self.assertEqual(res.checks[0].status, "failed")

    def test_validate_fix_no_tests_or_empty_tests_dir_inconclusive(self):
        (self.root / "test_app.py").unlink()
        (self.root / "tests").mkdir()
        write_exact(self.root / "tests" / "__init__.py", "")
        fix = {"file_path": "app.py", "fixed_code": "def add(a, b):\n    return a + b\n"}
        res = validator.validate_fix(fix, self.root)
        self.assertEqual(res.status, "inconclusive")

    def test_validate_fix_invalid_timeout_and_command_args(self):
        fix = {"file_path": "app.py", "fixed_code": "def add(a, b):\n    return a + b\n"}
        res_bool = validator.validate_fix(fix, self.root, timeout=True)
        self.assertEqual(res_bool.status, "error")
        self.assertIn("timeout must be a number", res_bool.errors[0])

        res_cmd = validator.validate_fix(fix, self.root, test_command=[123])
        self.assertEqual(res_cmd.status, "error")
        self.assertIn("strings or paths", res_cmd.errors[0])

    def test_validate_fix_multi_file(self):
        fix = {
            "files": [
                {"file_path": "app.py", "fixed_code": "def add(a, b):\n    return a + b\n"},
                {"file_path": "helper.py", "fixed_code": "VALUE = 2\n"},
            ]
        }
        res = validator.validate_fix(
            fix,
            self.root,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(res.status, "passed")
        self.assertEqual(res.file_paths, ["app.py", "helper.py"])
        self.assertEqual(res.checks_passed, 3)

    def test_validate_fix_path_traversal_and_root_relative_rejected(self):
        for bad_path in ["../evil.py", "C:\\evil.py", "/etc/passwd", "\\evil.py", "."]:
            with self.assertRaises(validator.ValidationError):
                validator._validate_relative_path(bad_path)
            res = validator.validate_fix({"file_path": bad_path, "fixed_code": "x = 1\n"}, self.root)
            self.assertEqual(res.status, "error")

    def test_validate_with_retry_succeeds_second_attempt_and_applies_final_fix(self):
        orig = read_exact(self.root / "app.py")
        bad_fix = {
            "file_path": "app.py",
            "original_code": orig,
            "fixed_code": "def add(a, b):\r\n    return a * b\r\n",
        }

        def regen(prev, ctx):
            self.assertEqual(ctx["attempt"], 1)
            return {
                "file_path": "app.py",
                "original_code": orig,
                "fixed_code": "def add(a, b):\r\n    return a + b\r\n",
            }

        retry = validator.validate_with_retry(
            bad_fix,
            self.root,
            regenerate_fix=regen,
            max_attempts=3,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertTrue(retry.passed)
        self.assertEqual(retry.attempt_count, 2)
        self.assertEqual(retry.stopped_reason, "passed")
        self.assertIsNotNone(retry.final_fix)

        applied = validator.apply_fix(retry.final_fix, self.root, confirm=lambda d: True)
        self.assertTrue(applied.applied)
        self.assertEqual(read_exact(self.root / "app.py"), "def add(a, b):\r\n    return a + b\r\n")

        rep = reporter.generate_report(retry, output_format="json")
        data = json.loads(rep)
        self.assertEqual(data["summary"]["validations_passed"], 1)
        self.assertEqual(data["results"][0]["attempt_count"], 2)

        text_rep = reporter.generate_report(retry, output_format="text")
        self.assertIn("Attempts: 2/3 (stopped: passed)", text_rep)

    def test_validate_with_retry_unchanged_none_exhausted_and_error(self):
        fix = {"file_path": "app.py", "fixed_code": "def add(a, b):\n    return a - b\n"}
        retry_same = validator.validate_with_retry(
            fix,
            self.root,
            regenerate_fix=lambda prev, ctx: dict(prev),
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(retry_same.stopped_reason, "unchanged_fix")

        retry_none = validator.validate_with_retry(
            fix,
            self.root,
            regenerate_fix=lambda prev, ctx: None,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(retry_none.stopped_reason, "no_new_fix")

        def boom(prev, ctx):
            raise RuntimeError("AI down")

        retry_err = validator.validate_with_retry(
            fix,
            self.root,
            regenerate_fix=boom,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(retry_err.stopped_reason, "regeneration_error")

        counter = {"n": 0}

        def different_bad(prev, ctx):
            counter["n"] += 1
            return {"file_path": "app.py", "fixed_code": f"def add(a, b):\n    return a - b - {counter['n']}\n"}

        retry_ex = validator.validate_with_retry(
            fix,
            self.root,
            regenerate_fix=different_bad,
            max_attempts=2,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(retry_ex.stopped_reason, "attempts_exhausted")

        passing_fix = {"file_path": "app.py", "fixed_code": "def add(a, b):\n    return a + b\n"}
        retry_stop = validator.validate_with_retry(
            passing_fix,
            self.root,
            regenerate_fix=lambda prev, ctx: self.fail("Should not regenerate on passed"),
            retry_on=("passed", "inconclusive", "failed"),
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        self.assertEqual(retry_stop.stopped_reason, "passed")

    def test_apply_fix_preview_reject_and_apply_with_backup(self):
        orig = read_exact(self.root / "app.py")
        fix = {
            "file_path": "app.py",
            "original_code": orig,
            "fixed_code": "def add(a, b):\r\n    return a + b\r\n",
        }
        self.assertIn("+    return a + b", validator.build_fix_diff(fix, self.root))

        preview = validator.apply_fix(fix, self.root, dry_run=True)
        self.assertEqual(preview.status, "previewed")
        self.assertFalse(preview.applied)

        rejected = validator.apply_fix(fix, self.root, confirm=lambda d: False)
        self.assertEqual(rejected.status, "rejected")
        self.assertFalse(rejected.applied)

        applied = validator.apply_fix(fix, self.root, confirm=lambda d: True)
        self.assertEqual(applied.status, "applied")
        self.assertTrue(applied.applied)
        self.assertTrue(Path(applied.backup_path).exists())
        self.assertEqual(read_exact(Path(applied.backup_path)), orig)
        self.assertEqual(read_exact(self.root / "app.py"), fix["fixed_code"])

        stale = validator.apply_fix(fix, self.root, confirm=lambda d: True)
        self.assertEqual(stale.status, "stale")
        self.assertFalse(stale.applied)

    def test_apply_fix_multifile_rollback_clears_state_and_backups(self):
        orig_app = read_exact(self.root / "app.py")
        orig_helper = read_exact(self.root / "helper.py")
        fix = {
            "files": [
                {
                    "file_path": "app.py",
                    "original_code": orig_app,
                    "fixed_code": "def add(a, b):\r\n    return a + b\r\n",
                },
                {
                    "file_path": "helper.py",
                    "original_code": orig_helper,
                    "fixed_code": "VALUE = 2\n",
                },
            ]
        }

        def tamper_during_confirm(diff: str) -> bool:
            write_exact(self.root / "helper.py", "VALUE = 999\n")
            return True

        res = validator.apply_fix(fix, self.root, confirm=tamper_during_confirm)
        self.assertEqual(res.status, "error")
        self.assertFalse(res.applied)
        self.assertEqual(res.applied_files, [])
        self.assertEqual(res.backup_paths, [])
        self.assertIsNone(res.backup_path)
        self.assertEqual(read_exact(self.root / "app.py"), orig_app)
        self.assertFalse((self.root / "app.py.bak").exists())

    def test_reporter_text_json_empty_and_edge_cases(self):
        orig = read_exact(self.root / "app.py")
        fix = {
            "file_path": "app.py",
            "original_code": orig,
            "fixed_code": "def add(a, b):\r\n    return a + b\r\n",
        }
        res = validator.validate_fix(
            fix,
            self.root,
            test_command=[sys.executable, "-m", "unittest", "discover", "-q"],
        )
        text_out = reporter.generate_report(res, output_format="text")
        self.assertIn("REVIEWBOT CLI REPORT", text_out)
        self.assertIn("All recorded validations passed.", text_out)

        out_file = self.root / "reports" / "report.json"
        json_out = reporter.generate_report(
            [res],
            output_format="json",
            output_path=out_file,
            metadata={"files_reviewed": 2, "issues_detected": None, "fixes_proposed": 1},
        )
        parsed = json.loads(json_out)
        self.assertEqual(parsed["summary"]["validations_passed"], 1)
        self.assertEqual(parsed["summary"]["files_reviewed"], 2)
        self.assertEqual(parsed["summary"]["issues_detected"], 0)
        self.assertTrue(out_file.exists())

        empty_text = reporter.generate_report([], output_format="text")
        self.assertIn("No validation results were provided.", empty_text)
        self.assertIn("No successful validation has been established.", empty_text)
        self.assertNotIn("All recorded validations passed.", empty_text)

        tuple_paths_res = {
            "file_path": "",
            "file_paths": ("a.py", "b.py"),
            "status": "passed",
            "checks": ["malformed_check", {"name": None, "status": "passed"}],
        }
        tuple_json = json.loads(reporter.generate_report(tuple_paths_res, output_format="json"))
        self.assertEqual(tuple_json["summary"]["files_reviewed"], 2)
        tuple_text = reporter.generate_report(tuple_paths_res, output_format="text")
        self.assertIn("File: a.py, b.py", tuple_text)
        self.assertIn("[UNKNOWN] malformed_check", tuple_text)
        self.assertIn("[PASSED] unnamed_check", tuple_text)

        err_res = validator.ValidationResult(file_path="", status="error", errors=["bad"])
        self.assertIn("File: Unknown", reporter.generate_report(err_res, output_format="text"))

        with self.assertRaises(ValueError):
            reporter.generate_report([], output_format=None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
