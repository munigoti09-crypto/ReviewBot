"""Tests for Work 1 CLI, file_reader, and pipeline integration."""

from pathlib import Path
from unittest.mock import patch

import pytest

from reviewbot.cli.commands import create_parser, main
from reviewbot.cli.file_reader import get_project_files, get_source_files


def test_get_project_files_filters_python_and_ignored_dirs(tmp_path: Path):
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("# readme\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "cached.py").write_text("x = 2\n", encoding="utf-8")

    files = get_project_files(str(tmp_path))
    assert files == ["app.py", "pkg/mod.py"]


def test_get_project_files_single_file_validation(tmp_path: Path):
    (tmp_path / "app.py").write_bytes(b"x = 1\n")
    (tmp_path / "data.txt").write_text("hello\n", encoding="utf-8")

    assert get_project_files(str(tmp_path), file_path="app.py") == ["app.py"]
    with pytest.raises(ValueError):
        get_project_files(str(tmp_path), file_path="data.txt")
    with pytest.raises(FileNotFoundError):
        get_project_files(str(tmp_path), file_path="missing.py")


def test_get_source_files_reads_python_only(tmp_path: Path):
    (tmp_path / "a.py").write_bytes(b"a = 1\n")
    (tmp_path / "b.txt").write_bytes(b"ignored\n")

    sources = get_source_files(str(tmp_path), ["a.py", "b.txt", "deleted.py"])
    assert sources == {"a.py": "a = 1\n"}


def test_cli_full_project_mode_invokes_pipeline(tmp_path: Path, capsys):
    (tmp_path / "app.py").write_bytes(b"x = 1\n")

    fake_result = {"report": "Mock Report Output", "summary": {"total_issues": 0}}
    with patch("reviewbot.core.pipeline.run_pipeline", return_value=fake_result) as mock_run:
        exit_code = main(["--all", "--repo", str(tmp_path), "--format", "json"])

    assert exit_code == 0
    mock_run.assert_called_once()
    kwargs = mock_run.call_args.kwargs
    assert kwargs["files"] == ["app.py"]
    assert kwargs["source_files"] == {"app.py": "x = 1\n"}
    assert kwargs["output_format"] == "json"

    captured = capsys.readouterr()
    assert "Mock Report Output" in captured.out


def test_parser_accepts_expected_flags():
    parser = create_parser()
    args = parser.parse_args(["--all", "--repo", ".", "--format", "json", "--no-tests", "-v"])
    assert args.full_project is True
    assert args.output_format == "json"
    assert args.no_tests is True
    assert args.verbose is True


def test_bare_cli_launches_interactive_chat(tmp_path: Path):
    with patch("reviewbot.cli.chat.run_interactive_chat", return_value=0) as mock_chat:
        exit_code = main(["--repo", str(tmp_path)])
    assert exit_code == 0
    mock_chat.assert_called_once_with(repo_path=str(tmp_path))


def test_interactive_chat_answers_question_and_exits(tmp_path: Path, capsys):
    from unittest.mock import MagicMock

    from reviewbot.cli.chat import run_interactive_chat

    (tmp_path / "app.py").write_bytes(b"def greet():\n    return 'hi'\n")
    mock_client = MagicMock()
    mock_client.complete.return_value = "The project defines `greet()` in `app.py`."

    with patch("reviewbot.cli.chat.Prompt.ask", side_effect=["What does app.py do?", "/exit"]):
        exit_code = run_interactive_chat(repo_path=str(tmp_path), llm_client=mock_client)

    assert exit_code == 0
    mock_client.complete.assert_called_once()
    user_prompt = mock_client.complete.call_args.kwargs["user_prompt"]
    assert "app.py" in user_prompt
    assert "def greet()" in user_prompt
    captured = capsys.readouterr()
    assert "greet()" in captured.out


def test_cli_applies_confirmed_fix_to_disk(tmp_path: Path):
    target = tmp_path / "helo.py"
    target.write_bytes(b'print("hello)\n')
    fix = {
        "file": "helo.py",
        "original_code": 'print("hello)\n',
        "fixed_code": 'print("hello")\n',
        "patch": "",
        "explanation": "Closed quote",
        "status": "proposed",
    }
    fake_result = {
        "files": ["helo.py"],
        "issues": [],
        "fixes": [fix],
        "validation_results": [{"file_path": "helo.py", "status": "inconclusive"}],
        "report": "",
        "summary": {
            "total_issues": 1,
            "fixes_proposed": 1,
            "fixes_validated": 0,
            "fixes_inconclusive": 1,
            "fixes_failed": 0,
        },
    }
    with (
        patch("reviewbot.core.pipeline.run_pipeline", return_value=fake_result),
        patch("reviewbot.cli.ui.confirm_apply_fixes", return_value=True),
    ):
        exit_code = main(["--all", "--repo", str(tmp_path)])

    assert exit_code == 0
    assert target.read_bytes() == b'print("hello")\n'
