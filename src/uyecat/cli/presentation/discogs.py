"""Presentation of Discogs runs: counters and ids only, never stored Discogs content."""

from rich.markup import escape
from rich.table import Table

from uyecat.app.scrape_discogs import DiscogsReport
from uyecat.app.stop import StopReason
from uyecat.domain.discogs import DiscogsSearchHit
from uyecat.utils.console import get_console

console = get_console()

_STOP_HINTS = {
    StopReason.interrupted: "stopped on request; re-run the same command to continue",
    StopReason.quota: "Discogs is throttling beyond what this run will wait; re-run later",
    StopReason.budget: "run budget spent; re-run the same command to continue",
}


def render_report(report: DiscogsReport) -> None:
    table = Table(
        title=f"discogs {report.target_type.value} {report.target_id} - {report.status.value}",
        show_header=False,
    )
    if report.task_id:
        table.add_row("task", str(report.task_id))
    for key, value in sorted(report.counters.items()):
        table.add_row(key, str(value))
    table.add_row("requests", str(report.requests))
    if report.stop_reason:
        table.add_row(
            "stopped",
            f"[warning]{report.stop_reason.value} - {_STOP_HINTS[report.stop_reason]}[/warning]",
        )
    if report.error:
        table.add_row("error", f"[danger]{escape(report.error)}[/danger]")
    console.print(table)


def render_hits(hits: list[DiscogsSearchHit]) -> None:
    """Search results are fetched live, so showing them is not showing stored data."""
    if not hits:
        console.print("[warning]No matches.[/warning]")
        return
    table = Table(title="Discogs search")
    table.add_column("id")
    table.add_column("title")
    table.add_column("year")
    table.add_column("country")
    for hit in hits:
        table.add_row(str(hit.id), escape(hit.title), hit.year, escape(hit.country))
    console.print(table)
