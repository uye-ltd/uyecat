"""Presentation of catalog reports."""

from rich.markup import escape
from rich.table import Table

from uyecat.app.dto import (
    ScrapeReport,
)
from uyecat.app.scrape_label import (
    LabelReport,
)
from uyemanager.cli.presentation.stops import (
    add_stop_row,
    resume,
)
from uyemanager.utils.console import (
    get_console,
)

console = get_console()


def render_label(report: LabelReport) -> None:
    title = f"{escape(report.label)} — " + ("dry run" if report.dry_run else report.status.value)
    table = Table(title=title, show_header=False)
    table.add_row("task id", str(report.task_id))
    table.add_row("candidates", str(report.candidates))
    if report.dry_run:
        table.add_row("estimated requests", f"~{report.estimated_requests}")
    for key, value in sorted(report.counters.items()):
        table.add_row(f"total {key}", str(value))
    for key, value in sorted(report.attempt_counters.items()):
        table.add_row(f"attempt {key}", str(value))
    if report.truncated:
        table.add_row(
            "truncated",
            "[warning]more hits than search can page through; narrow with --year[/warning]",
        )
    add_stop_row(table, report.stop_reason, resume(report.task_id))
    if report.error:
        table.add_row("error", f"[danger]{escape(report.error)}[/danger]")
    console.print(table)


def render_report(report: ScrapeReport) -> None:
    title = f"{escape(report.artist.name)} ({report.artist.source_id.value})"
    table = Table(title=title, show_header=False)
    table.add_row(
        "status", report.status.value + (" [dim](dry run)[/dim]" if report.dry_run else "")
    )
    table.add_row("task id", str(report.task_id))
    for key, value in sorted(report.counters.items()):
        table.add_row(f"total {key}", str(value))
    for key, value in sorted(report.attempt_counters.items()):
        table.add_row(f"attempt {key}", str(value))
    add_stop_row(table, report.stop_reason, resume(report.task_id))
    if report.error:
        table.add_row("error", f"[danger]{escape(report.error)}[/danger]")
    console.print(table)
