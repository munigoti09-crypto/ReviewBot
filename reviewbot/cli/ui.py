"""Terminal UI components for ReviewBot CLI powered by Rich."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

console = Console()
err_console = Console(stderr=True)


def print_banner(version: str, mode: str, repo_path: str) -> None:
    """Display a minimal, Claude Code-inspired startup banner."""
    header = Text()
    header.append("◆ ", style="bold cyan")
    header.append("ReviewBot CLI", style="bold white")
    header.append(f"  v{version}", style="dim")
    header.append("\n")
    header.append("Mode: ", style="dim")
    header.append(mode, style="cyan")
    header.append("  •  ", style="dim")
    header.append("Repo: ", style="dim")
    header.append(repo_path, style="white")

    console.print(
        Panel(
            header,
            box=box.ROUNDED,
            border_style="bright_black",
            padding=(0, 2),
        )
    )


@contextmanager
def stage_spinner(message: str) -> Iterator[None]:
    """Show a clean spinner while a pipeline stage is executing."""
    with console.status(f"[cyan]{message}[/cyan]", spinner="dots", spinner_style="cyan"):
        yield


def print_error(message: str) -> None:
    """Print an error message to stderr."""
    err_console.print(f"[bold red]✗ Error:[/bold red] {message}")


def print_warning(message: str) -> None:
    """Print a warning message."""
    console.print(f"[bold yellow]![/bold yellow] [yellow]{message}[/yellow]")


def print_info(message: str) -> None:
    """Print a subtle informational message."""
    console.print(f"[dim]• {message}[/dim]")


def print_scan_summary(
    files: list[str],
    mode_label: str,
    diff_stats: Optional[tuple[int, int, int]] = None,
) -> None:
    """Display project scanning results."""
    detail = f"{len(files)} Python file(s) queued"
    if diff_stats is not None:
        total_changed, added, deleted = diff_stats
        detail = (
            f"{total_changed} changed file(s) ({len(files)} Python)  "
            f"[green]+{added}[/green] / [red]-{deleted}[/red]"
        )
    console.print(f"[green]✓[/green] [bold]Project scanning[/bold] [dim]({mode_label})[/dim]  {detail}")
    for file_name in files:
        console.print(f"    [dim]├─[/dim] {file_name}")


def print_pipeline_stages(result: dict[str, Any]) -> None:
    """Render stage-by-stage completion indicators for the pipeline."""
    summary = result.get("summary", {})
    issues = [i for i in result.get("issues", []) if i.get("code") != "MISSING_TOOL"]
    missing_tools = [i for i in result.get("issues", []) if i.get("code") == "MISSING_TOOL"]
    total_issues = summary.get("total_issues", len(issues))
    fixes_proposed = summary.get("fixes_proposed", 0)
    fixes_validated = summary.get("fixes_validated", 0)
    fixes_inconclusive = summary.get("fixes_inconclusive", 0)
    fixes_failed = summary.get("fixes_failed", 0)

    if total_issues == 0:
        console.print("[green]✓[/green] [bold]Code analysis[/bold]  [green]0 issues detected[/green]")
    else:
        console.print(f"[yellow]![/yellow] [bold]Code analysis[/bold]  [yellow]{total_issues} issue(s) detected[/yellow]")

    for mt in missing_tools:
        print_warning(f"{mt.get('tool', 'analyzer')}: {mt.get('message', 'tool unavailable')}")

    if total_issues == 0:
        console.print("[dim]– AI review        skipped (no issues)[/dim]")
        console.print("[dim]– Fix generation   skipped (no issues)[/dim]")
        console.print("[dim]– Fix validation   skipped (no issues)[/dim]")
    else:
        console.print("[green]✓[/green] [bold]AI review[/bold]      root-cause analysis complete")
        if fixes_proposed > 0:
            console.print(f"[green]✓[/green] [bold]Fix generation[/bold]  {fixes_proposed} fix(es) generated")
        else:
            console.print("[red]✗[/red] [bold]Fix generation[/bold]  no fixes produced")

        if fixes_failed == 0 and fixes_validated > 0:
            console.print(
                f"[green]✓[/green] [bold]Fix validation[/bold]  [green]{fixes_validated} passed[/green]"
            )
        elif fixes_failed == 0 and fixes_inconclusive > 0:
            console.print(
                f"[yellow]![/yellow] [bold]Fix validation[/bold]  "
                f"[yellow]{fixes_inconclusive} syntax ok (no tests found)[/yellow]"
            )
        elif fixes_failed > 0:
            console.print(
                f"[red]✗[/red] [bold]Fix validation[/bold]  "
                f"[green]{fixes_validated} passed[/green], [red]{fixes_failed} failed[/red]"
            )
        else:
            console.print("[dim]– Fix validation   no fixes to validate[/dim]")

    console.print("[green]✓[/green] [bold]Final report[/bold]   ready")


def print_issues_table(issues: list[dict[str, Any]]) -> None:
    """Display detected issues in a clean Rich table."""
    actionable = [i for i in issues if i.get("code") != "MISSING_TOOL"]
    if not actionable:
        return

    table = Table(
        title="Detected Issues",
        title_style="bold white",
        box=box.SIMPLE_HEAD,
        show_edge=False,
        pad_edge=False,
        header_style="bold dim",
    )
    table.add_column("File", style="cyan", no_wrap=True)
    table.add_column("Line", justify="right", style="dim", width=5)
    table.add_column("Tool", style="magenta", width=8)
    table.add_column("Code", style="white", width=8)
    table.add_column("Severity", width=9)
    table.add_column("Message", overflow="fold")

    severity_styles = {
        "high": "bold red",
        "error": "bold red",
        "medium": "yellow",
        "warning": "yellow",
        "low": "dim cyan",
    }

    for issue in actionable:
        sev = str(issue.get("severity", "low")).lower()
        sev_style = severity_styles.get(sev, "white")
        line_val = issue.get("line")
        line_str = str(line_val) if line_val is not None else "-"
        table.add_row(
            str(issue.get("file", "")),
            line_str,
            str(issue.get("tool", "")),
            str(issue.get("code", "")),
            Text(sev.upper(), style=sev_style),
            str(issue.get("message", "")),
        )

    console.print()
    console.print(table)


def _validation_to_dict(val: Any) -> dict[str, Any]:
    if isinstance(val, dict):
        return val
    if hasattr(val, "to_dict"):
        return val.to_dict()
    return {
        "file_path": getattr(val, "file_path", ""),
        "status": getattr(val, "status", "unknown"),
        "duration_seconds": getattr(val, "duration_seconds", 0.0),
        "checks": getattr(val, "checks", []),
        "errors": getattr(val, "errors", []),
    }


def print_fixes_and_validations(
    fixes: list[dict[str, Any]],
    validation_results: list[Any],
) -> None:
    """Display AI-generated fixes, diffs, and validation outcomes."""
    if not fixes and not validation_results:
        return

    val_by_file: dict[str, dict[str, Any]] = {}
    for val in validation_results:
        vd = _validation_to_dict(val)
        val_by_file[str(vd.get("file_path", ""))] = vd

    console.print()
    for fix in fixes:
        file_path = str(fix.get("file", ""))
        fix_status = str(fix.get("status", "unknown")).lower()
        val_info = val_by_file.get(file_path, {})
        val_status = str(val_info.get("status", "")).lower()

        if val_status == "passed":
            badge = "[bold green]VALIDATED[/bold green]"
            border = "green"
        elif val_status == "inconclusive":
            badge = "[bold yellow]SYNTAX OK (NO TESTS)[/bold yellow]"
            border = "yellow"
        elif fix_status == "unchanged":
            badge = "[dim]UNCHANGED[/dim]"
            border = "bright_black"
        else:
            badge = "[bold red]FAILED[/bold red]"
            border = "red"

        explanation = str(fix.get("explanation", "")).strip()
        if explanation:
            console.print(
                Panel(
                    f"{badge}  [bold]{file_path}[/bold]\n\n[white]{explanation}[/white]",
                    box=box.ROUNDED,
                    border_style=border,
                    padding=(0, 2),
                )
            )
        else:
            console.print(f"{badge}  [bold]{file_path}[/bold]")

        patch = str(fix.get("patch", "")).strip()
        if patch:
            console.print(
                Panel(
                    Syntax(patch, "diff", theme="monokai", word_wrap=True),
                    title="[dim]Proposed Patch[/dim]",
                    box=box.ROUNDED,
                    border_style="bright_black",
                    padding=(0, 1),
                )
            )

        for err in val_info.get("errors", []):
            console.print(f"  [red]✗ {err}[/red]")


def print_final_summary(
    result: dict[str, Any],
    output_path: Optional[str] = None,
) -> None:
    """Display the final ReviewBot summary panel."""
    summary = result.get("summary", {})
    files_count = len(result.get("files", []))
    total_issues = summary.get("total_issues", 0)
    fixes_proposed = summary.get("fixes_proposed", 0)
    fixes_validated = summary.get("fixes_validated", 0)
    fixes_inconclusive = summary.get("fixes_inconclusive", 0)
    fixes_failed = summary.get("fixes_failed", 0)

    table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2))
    table.add_column("Metric", style="dim")
    table.add_column("Value", style="bold")

    table.add_row("Files reviewed", str(files_count))
    table.add_row("Issues detected", f"[yellow]{total_issues}[/yellow]" if total_issues else "[green]0[/green]")
    table.add_row("Fixes proposed", str(fixes_proposed))
    table.add_row("Validations passed", f"[green]{fixes_validated}[/green]")
    if fixes_inconclusive:
        table.add_row("Syntax ok (no tests)", f"[yellow]{fixes_inconclusive}[/yellow]")
    table.add_row("Validations failed", f"[red]{fixes_failed}[/red]" if fixes_failed else "0")
    if output_path:
        table.add_row("Report saved", f"[cyan]{output_path}[/cyan]")

    border = "green" if fixes_failed == 0 else "yellow"
    console.print()
    console.print(
        Panel(
            table,
            title="[bold]ReviewBot Summary[/bold]",
            box=box.ROUNDED,
            border_style=border,
            padding=(0, 2),
        )
    )


def get_validated_fixes(
    fixes: list[dict[str, Any]],
    validation_results: list[Any],
) -> list[dict[str, Any]]:
    """Return fixes that were both proposed and passed validation."""
    passed_files = {
        str(_validation_to_dict(v).get("file_path", ""))
        for v in validation_results
        if str(_validation_to_dict(v).get("status", "")).lower() in ("passed", "inconclusive")
    }
    return [
        f
        for f in fixes
        if f.get("status") == "proposed" and str(f.get("file", "")) in passed_files
    ]


def confirm_apply_fixes(validated_fixes: list[dict[str, Any]]) -> bool:
    """Prompt the user in interactive terminals before applying validated fixes."""
    if not validated_fixes or not sys.stdin.isatty():
        return False

    console.print()
    return Confirm.ask(
        f"[bold cyan]Apply {len(validated_fixes)} validated fix(es) to disk?[/bold cyan]",
        default=False,
    )
