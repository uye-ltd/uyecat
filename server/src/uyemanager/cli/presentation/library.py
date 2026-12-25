"""Presentation of catalog reports."""

from datetime import datetime

from rich.markup import escape
from rich.table import Table

from uyecat.app.quota import (
    QuotaView,
)
from uyecat.app.scan_library import (
    ScanReport,
)
from uyecat.domain.models import (
    LibraryStatus,
    RateLimit,
)
from uyemanager.app.deepen import (
    DeepenReport,
)
from uyemanager.app.library_status import (
    LibraryView,
)
from uyemanager.app.queries import (
    CostEstimate,
)
from uyemanager.cli.presentation.stops import (
    FROM_THE_START,
    RERUN,
    add_stop_row,
    resume,
)
from uyemanager.utils.console import (
    get_console,
)

console = get_console()
SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60


def render(report: ScanReport) -> None:
    table = Table(title=f"{report.source.value} — {report.status.value}", show_header=False)
    table.add_row("task id", str(report.task_id))
    for key, value in sorted(report.counters.items()):
        table.add_row(f"total {key}", str(value))
    for key, value in sorted(report.attempt_counters.items()):
        table.add_row(f"attempt {key}", str(value))
    add_stop_row(table, report.stop_reason, _how_to_continue(report))
    if report.error:
        table.add_row("error", f"[danger]{escape(report.error)}[/danger]")
    console.print(table)


def render_deepen(report: DeepenReport) -> None:
    title = "deepen — dry run" if report.dry_run else f"deepen — {report.status.value}"
    table = Table(title=title, show_header=False)
    table.add_row("task id", str(report.task_id))
    table.add_row("artists owed", str(report.candidates))
    table.add_row("estimated requests", estimate_row(report.estimate))
    for key, value in sorted(report.counters.items()):
        table.add_row(f"total {key}", str(value))
    for key, value in sorted(report.attempt_counters.items()):
        table.add_row(f"attempt {key}", str(value))
    add_stop_row(
        table, report.stop_reason, resume(report.task_id) if report.refreshes_all else RERUN
    )
    if report.error:
        table.add_row("error", f"[danger]{escape(report.error)}[/danger]")
    console.print(table)


def _how_to_continue(report: ScanReport) -> str:
    if not report.source.incremental:
        return FROM_THE_START
    return resume(report.task_id) if report.forced else RERUN


def render_status(view: LibraryView, stale_after: int) -> None:
    render_counts(view.status)
    render_cost(view.cost, stale_after)
    render_quota(view.quota)


def render_cost(cost: CostEstimate, stale_after: int) -> None:
    table = Table(title="deepen cost", show_header=False)
    table.add_row(f"artists owed (stale-after {stale_after}d)", str(cost.artists))
    table.add_row("albums each", _round(cost.albums_per_artist))
    table.add_row("albums total", _round(cost.albums))
    table.add_row("requests", estimate_row(cost))
    console.print(table)


def estimate_row(cost: CostEstimate) -> str:
    requests = cost.requests
    if requests is None:
        return "[dim]— (nothing walked yet to measure)[/dim]"
    return f"~{_round(requests)}"


def render_quota(quota: QuotaView) -> None:
    """Show what the allowance forbids right now, and until when."""
    table = Table(title="quota", show_header=False)
    if not quota.limits:
        table.add_row("", "[info]nothing refused yet[/info]")
    for limit in quota.limits:
        table.add_row(limit.endpoint_group, _quota_state(limit, quota.now))
    console.print(table)


def render_counts(view: LibraryStatus) -> None:
    table = Table(title="library", show_header=False)
    table.add_row(
        "playlists",
        f"{view.playlists} total · {view.playlists_fresh} fresh · {view.playlists_stale} stale",
    )
    table.add_row("playlist tracks", str(view.playlist_tracks))
    table.add_row(
        "artists",
        f"{view.artists} total · {view.artists_fetched} fetched · "
        f"{view.artists_never_fetched} never fetched",
    )
    table.add_row("albums", str(view.albums))
    table.add_row("tracks", str(view.tracks))
    console.print(table)


def _round(value: float | None) -> str:
    """Render a measured figure, or a dash — never a number we made up."""
    return "—" if value is None else f"{value:,.0f}".replace(",", " ")


def _quota_state(limit: RateLimit, now: datetime) -> str:
    if limit.resets_at <= now:
        return "clear"
    left = limit.resets_at - now
    minutes = int(left.total_seconds() // SECONDS_PER_MINUTE)
    hours, rest = divmod(minutes, MINUTES_PER_HOUR)
    ago = f"{hours}h {rest}m" if hours else f"{minutes}m"
    return f"[warning]blocked until {limit.resets_at:%H:%M UTC} (in {ago})[/warning]"
