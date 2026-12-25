"""Presentation of Bandcamp runs: counters and ids only."""

from rich.markup import escape
from rich.table import Table

from uyecat.app.scrape_bandcamp import (
    SEARCH_RESULT_CAPS,
    BandcampReport,
)
from uyecat.app.stop import (
    StopReason,
)
from uyecat.domain.bandcamp import (
    BandcampAccountStatus,
    BandcampEntityType,
    BandcampSearchHit,
)
from uyemanager.cli.presentation.stops import (
    add_stop_row,
    resume,
)
from uyemanager.utils.console import (
    get_console,
)

console = get_console()

_QUOTA_HINT = "Bandcamp asked for a longer wait than this run allows"
_SEARCH_CAP_HINT = (
    "Bandcamp search returns at most "
    f"{SEARCH_RESULT_CAPS[BandcampEntityType.album]} albums, "
    f"{SEARCH_RESULT_CAPS[BandcampEntityType.account]} accounts and "
    f"{SEARCH_RESULT_CAPS[BandcampEntityType.track]} tracks for a query; some matches may be "
    "missing. For a capped account search, pin the account with --account-url/--account-id."
)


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
    # Failed and skipped releases do not add up over attempts, so only this run has them.
    for key, value in sorted(report.attempt_counters.items()):
        if key not in report.counters:
            table.add_row(key, str(value))
    table.add_row("requests", str(report.requests))
    if report.search_capped:
        table.add_row("search_capped", "[warning]yes[/warning]")
        table.add_row("hint", _SEARCH_CAP_HINT)
    if report.task_id:
        hint = _QUOTA_HINT if report.stop_reason is StopReason.quota else None
        add_stop_row(table, report.stop_reason, resume(report.task_id), hint=hint)
    if report.error:
        table.add_row("error", f"[danger]{escape(report.error)}[/danger]")
    console.print(table)


def render_search_hits(hits: tuple[BandcampSearchHit, ...]) -> None:
    """Search results are fetched live, so showing them is not showing stored data."""
    if not hits:
        console.print("[warning]No matches.[/warning]")
        return
    table = Table(title="Bandcamp search")
    for column in ("id", "kind", "name", "location", "url"):
        table.add_column(column)
    for hit in hits:
        kind = "label" if hit.is_label else "artist"
        table.add_row(
            str(hit.id),
            kind,
            escape(hit.name),
            escape(hit.location),
            escape(hit.url),
        )
    console.print(table)


def render_statuses(statuses: list[BandcampAccountStatus]) -> None:
    if not statuses:
        console.print("[warning]No Bandcamp accounts stored.[/warning]")
        return
    table = Table(title=f"Bandcamp accounts ({len(statuses)})")
    table.add_column("id")
    table.add_column("name", overflow="fold")
    table.add_column("host", overflow="fold")
    table.add_column("kind")
    table.add_column("releases", overflow="fold")
    table.add_column("listing", overflow="fold")
    for row in statuses:
        kind = "stub" if row.is_stub else ("label" if row.is_label else "artist")
        if row.is_stub:
            listing = "—"
        elif row.listing_completed:
            listing = "complete"
        else:
            total = f"/{row.total_pages}" if row.total_pages else ""
            listing = f"page {row.next_page}{total}"
        releases = f"{row.listed} listed, {row.fetched} fetched, {row.stubs} stubs, {row.gone} gone"
        table.add_row(
            str(row.account_id),
            escape(row.name),
            escape(row.host),
            kind,
            releases,
            listing,
        )
    console.print(table)
