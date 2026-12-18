"""Presentation of catalog reports."""

from rich.table import Table

from spotify_scraper.app.albums import DEFAULT_ALBUM_BATCH as ALBUM_BATCH
from spotify_scraper.app.dto import ScrapeReport
from spotify_scraper.app.scrape_label import (
    LabelReport,
)
from spotify_scraper.infra.spotify.pagination import SAFE_PAGE_LIMIT as SEARCH_PAGE
from spotify_scraper.utils.console import get_console

console = get_console()


def render_label(report: LabelReport) -> None:
    title = f"{report.label} — " + ("dry run" if report.dry_run else report.status.value)
    table = Table(title=title, show_header=False)
    table.add_row("task id", str(report.task_id))
    table.add_row("candidates", str(report.candidates))
    if report.dry_run:
        table.add_row("estimated requests", f"~{estimate(report.candidates)}")
    for key, value in sorted(report.counters.items()):
        table.add_row(f"total {key}", str(value))
    for key, value in sorted(report.attempt_counters.items()):
        table.add_row(f"attempt {key}", str(value))
    if report.truncated:
        table.add_row(
            "truncated",
            "[warning]more hits than search can page through; narrow with --year[/warning]",
        )
    if report.stop_reason:
        table.add_row(
            "stopped",
            f"[warning]{report.stop_reason.value} — {report.stop_reason.hint}[/warning]",
        )
    if report.error:
        table.add_row("error", f"[danger]{report.error}[/danger]")
    console.print(table)


def estimate(candidates: int) -> int:
    """Roughly: a search page per 10 hits, an album batch per 20, a track page each."""
    return candidates // SEARCH_PAGE + candidates // ALBUM_BATCH + candidates


def render_report(report: ScrapeReport) -> None:
    title = f"{report.artist.name} ({report.artist.source_id.value})"
    table = Table(title=title, show_header=False)
    table.add_row(
        "status", report.status.value + (" [dim](dry run)[/dim]" if report.dry_run else "")
    )
    table.add_row("task id", str(report.task_id))
    for key, value in sorted(report.counters.items()):
        table.add_row(f"total {key}", str(value))
    for key, value in sorted(report.attempt_counters.items()):
        table.add_row(f"attempt {key}", str(value))
    if report.error:
        table.add_row("error", f"[danger]{report.error}[/danger]")
    console.print(table)
