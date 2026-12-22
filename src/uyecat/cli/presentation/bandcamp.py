"""Presentation of Bandcamp runs: counters and ids only."""

from rich.markup import escape
from rich.table import Table

from uyecat.app.scrape_bandcamp import BandcampReport
from uyecat.app.stop import StopReason
from uyecat.utils.console import get_console

console = get_console()

_STOP_HINTS = {
    StopReason.interrupted: "stopped on request; re-run the same command to continue",
    StopReason.quota: "Bandcamp asked for a longer wait than this run allows; re-run later",
    StopReason.budget: "run budget spent; re-run the same command to continue",
}


def render_report(report: BandcampReport) -> None:
    subject = escape(report.url)
    if report.release_id is not None and report.item_type is not None:
        subject = f"{report.item_type.value} {report.release_id}"
    elif report.account_id is not None:
        subject = f"{report.account_id}"
    table = Table(
        title=f"bandcamp {report.kind} {subject} - {report.status.value}", show_header=False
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
