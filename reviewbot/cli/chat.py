"""Interactive AI assistant interface for ReviewBot CLI."""

from __future__ import annotations

import sys
from typing import Optional

from rich import box
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from rich.text import Text

from reviewbot import __version__
from reviewbot.ai_agent.llm_client import BaseLLMClient, LLMError, get_llm_client
from reviewbot.cli import ui
from reviewbot.cli.file_reader import get_project_files, get_source_files
from reviewbot.core.config import LLMConfig

MAX_CONTEXT_CHARS = 60_000

SYSTEM_PROMPT = (
    "You are ReviewBot, an expert AI software engineering assistant embedded in the terminal.\n"
    "Answer the user's questions about the repository accurately, concisely, and directly.\n"
    "Cite exact file paths and symbol names from the provided project context. "
    "If something is not visible in the provided context, say so clearly."
)


def _build_project_context(repo_path: str) -> tuple[list[str], str]:
    """Collect Python files and build a bounded source-code context string."""
    try:
        files = get_project_files(repo_path=repo_path)
    except (FileNotFoundError, ValueError):
        return [], ""

    sources = get_source_files(repo_path=repo_path, file_paths=files)
    chunks: list[str] = []
    total_chars = 0

    for rel_path in files:
        content = sources.get(rel_path)
        if content is None:
            continue
        block = f"### File: {rel_path}\n```python\n{content}\n```\n"
        if total_chars + len(block) > MAX_CONTEXT_CHARS:
            remaining = len(files) - len(chunks)
            chunks.append(f"\n[... {remaining} additional file(s) omitted to fit context limit ...]\n")
            break
        chunks.append(block)
        total_chars += len(block)

    return files, "\n".join(chunks)


def _print_chat_header(repo_path: str, file_count: int, config: LLMConfig) -> None:
    """Display the Claude Code-inspired interactive assistant header."""
    header = Text()
    header.append("◆ ", style="bold cyan")
    header.append("ReviewBot AI", style="bold white")
    header.append(f"  v{__version__}", style="dim")
    header.append("\n")
    header.append("Model: ", style="dim")
    header.append(f"{config.provider}/{config.model}", style="cyan")
    header.append("  •  ", style="dim")
    header.append("Files: ", style="dim")
    header.append(str(file_count), style="white")
    header.append("  •  ", style="dim")
    header.append("Repo: ", style="dim")
    header.append(repo_path, style="white")

    ui.console.print(
        Panel(
            header,
            box=box.ROUNDED,
            border_style="bright_black",
            padding=(0, 2),
        )
    )
    ui.console.print(
        "[dim]Ask anything about this project, or type [cyan]/review[/cyan], "
        "[cyan]/changes[/cyan], [cyan]/staged[/cyan], [cyan]/files[/cyan], "
        "[cyan]/help[/cyan], or [cyan]/exit[/cyan].[/dim]"
    )


def _print_help() -> None:
    """Display available interactive slash commands."""
    ui.console.print(
        Panel(
            "[cyan]/review [file][/cyan]   Run static analysis, AI fixes & validation\n"
            "[cyan]/changes[/cyan]         Review unstaged Git changes\n"
            "[cyan]/staged[/cyan]          Review staged Git changes\n"
            "[cyan]/files[/cyan]           List Python files indexed in the project\n"
            "[cyan]/clear[/cyan]           Clear conversation history\n"
            "[cyan]/exit[/cyan]            Exit ReviewBot AI",
            title="[bold]Commands[/bold]",
            box=box.ROUNDED,
            border_style="bright_black",
            padding=(0, 2),
        )
    )


def run_interactive_chat(
    repo_path: str,
    llm_client: Optional[BaseLLMClient] = None,
) -> int:
    """Launch the interactive AI assistant REPL for a Python project.

    Args:
        repo_path: Absolute path to the repository or project directory.
        llm_client: Optional pre-configured LLM client (used for testing).

    Returns:
        Exit status code (0 for normal exit).
    """
    config = LLMConfig.from_env()
    with ui.stage_spinner("Indexing project files..."):
        files, project_context = _build_project_context(repo_path)

    _print_chat_header(repo_path=repo_path, file_count=len(files), config=config)

    client: Optional[BaseLLMClient] = llm_client
    history: list[tuple[str, str]] = []

    while True:
        try:
            ui.console.print()
            user_input = Prompt.ask("[bold cyan]›[/bold cyan]").strip()
        except (EOFError, KeyboardInterrupt):
            ui.console.print("\n[dim]Goodbye.[/dim]")
            return 0

        if not user_input:
            continue

        lower = user_input.lower()
        if lower in ("/exit", "/quit", "exit", "quit"):
            ui.console.print("[dim]Goodbye.[/dim]")
            return 0

        if lower == "/help":
            _print_help()
            continue

        if lower == "/clear":
            history.clear()
            ui.print_info("Conversation history cleared.")
            continue

        if lower == "/files":
            if not files:
                ui.print_info("No Python files found in this directory.")
            else:
                for f in files:
                    ui.console.print(f"  [dim]•[/dim] {f}")
            continue

        if lower.startswith("/review"):
            from reviewbot.cli.commands import main as cli_main

            parts = user_input.split(maxsplit=1)
            argv = ["--all", "--repo", repo_path]
            if len(parts) == 2 and parts[1].strip():
                argv.extend(["--file", parts[1].strip()])
            cli_main(argv)
            continue

        if lower == "/changes":
            from reviewbot.cli.commands import main as cli_main

            cli_main(["--unstaged", "--repo", repo_path])
            continue

        if lower == "/staged":
            from reviewbot.cli.commands import main as cli_main

            cli_main(["--staged", "--repo", repo_path])
            continue

        if client is None:
            try:
                client = get_llm_client(config)
            except Exception as exc:
                ui.print_error(f"Could not initialize AI client: {exc}")
                continue

        history_text = ""
        if history:
            recent = history[-6:]
            history_text = "\n\n## Recent Conversation\n" + "\n".join(
                f"User: {q}\nAssistant: {a}" for q, a in recent
            )

        user_prompt = (
            f"## Project Files ({len(files)} total)\n"
            f"{project_context or '(No Python files found)'}"
            f"{history_text}\n\n"
            f"## User Question\n{user_input}"
        )

        try:
            with ui.stage_spinner("Thinking..."):
                reply = client.complete(system_prompt=SYSTEM_PROMPT, user_prompt=user_prompt)
        except LLMError as exc:
            ui.print_error(str(exc))
            continue
        except Exception as exc:
            ui.print_error(f"Unexpected error: {exc}")
            continue

        history.append((user_input, reply))
        ui.console.print()
        ui.console.print(
            Panel(
                Markdown(reply),
                box=box.ROUNDED,
                border_style="bright_black",
                padding=(0, 2),
            )
        )
