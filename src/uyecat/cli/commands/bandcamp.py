from typing import Annotated

import typer
from typer import Argument, Context, Option, Typer

from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from uyecat.app.stop import RunLimits
from uyecat.cli.presentation.bandcamp import (
    render_report,
    render_search_hits,
    render_statuses,
)
from uyecat.cli.progress import progress_for
from uyecat.cli.runner import resolve_format, run_with_bandcamp
from uyecat.core.container import BandcampContext
from uyecat.domain.bandcamp import BandcampAccountStatus, BandcampSearchHit
from uyecat.domain.models import TaskStatus
from uyecat.domain.ports import ProgressReporter
from uyecat.utils.console import get_console
from uyecat.utils.output import OutputFormat, render_output

console = get_console()

app = Typer(
    help=(
        "Collect Bandcamp accounts and releases into the `bandcamp` schema. "
        "An account run reads the account, its listing page by page, then the releases; "
        "a release run reads one album or track URL."
    )
)

search_app = Typer(help="Search Bandcamp live; nothing is stored.")
app.add_typer(search_app, name="search")

ForceOption = Annotated[
    bool,
    Option("--force", help="Restart the listing and refetch every listed release."),
]
RefreshOption = Annotated[
    bool,
    Option(
        "--refresh",
        help="Re-walk the listing and fetch new releases without refetching stored ones.",
    ),
]
MaxRequestsOption = Annotated[
    int | None,
    Option("--max-requests", min=1, help="Stop once this run has spent that many requests."),
]
MaxReleasesOption = Annotated[
    int | None,
    Option("--max-releases", min=1, help="Stop after fetching this many releases this run."),
]
ExactOption = Annotated[
    bool,
    Option("--exact", help="Require the searched account name to match exactly."),
]
AccountUrlOption = Annotated[
    str | None,
    Option("--account-url", help="Use this account URL instead of resolving a name."),
]
AccountIdOption = Annotated[
    int | None,
    Option("--account-id", min=1, help="Pick this account id from the name search."),
]
StrictOption = Annotated[
    bool,
    Option("--strict", help="Only releases where the searched name is the main artist."),
]
WithFeaturesOption = Annotated[
    bool,
    Option(
        "--with-features",
        help="Also include releases where the name appears only in the title (guest/remix).",
    ),
]


@search_app.command("artist")
def search_artist(
    ctx: Context,
    query: Annotated[str, Argument(help="Artist name to search for.")],
    limit: Annotated[int, Option("--limit", "-n", min=1, max=50)] = 10,
) -> None:
    """Search Bandcamp for artist accounts; prints ids and URLs only."""
    _search(ctx, query, limit)


@search_app.command("label")
def search_label(
    ctx: Context,
    query: Annotated[str, Argument(help="Label name to search for.")],
    limit: Annotated[int, Option("--limit", "-n", min=1, max=50)] = 10,
) -> None:
    """Search Bandcamp for label accounts; prints ids and URLs only."""
    _search(ctx, query, limit)


def _search(ctx: Context, query: str, limit: int) -> None:
    fmt = resolve_format(ctx)

    async def handler(context: BandcampContext) -> tuple[BandcampSearchHit, ...]:
        hits = await _use_case(context).search_accounts(query)
        return hits[:limit]

    hits = run_with_bandcamp(handler)
    payload = [
        {
            "kind": hit.kind.value,
            "id": hit.id,
            "name": hit.name,
            "url": hit.url,
            "location": hit.location,
            "is_label": hit.is_label,
        }
        for hit in hits
    ]
    render_output(payload, fmt, text_render=lambda: render_search_hits(hits))


@app.command("status")
def bandcamp_status(
    ctx: Context,
    account: Annotated[
        str | None,
        Option("--account", "-a", help="Filter by account id, name or host substring."),
    ] = None,
) -> None:
    """Show stored Bandcamp accounts, listing progress and release counts."""
    fmt = resolve_format(ctx)

    async def handler(context: BandcampContext) -> list[BandcampAccountStatus]:
        async with context.uow_factory() as uow:
            statuses = await uow.bandcamp.account_statuses()
        if account:
            needle = account.casefold()
            statuses = [
                row
                for row in statuses
                if needle in f"{row.account_id} {row.name} {row.host}".casefold()
            ]
        return statuses

    statuses = run_with_bandcamp(handler)
    payload = [
        {
            "account_id": row.account_id,
            "name": row.name,
            "host": row.host,
            "is_label": row.is_label,
            "is_stub": row.is_stub,
            "listed": row.listed,
            "fetched": row.fetched,
            "stubs": row.stubs,
            "gone": row.gone,
            "next_page": row.next_page,
            "total_pages": row.total_pages,
            "listing_completed": row.listing_completed,
        }
        for row in statuses
    ]
    render_output(payload, fmt, text_render=lambda: render_statuses(statuses))


@app.command("account")
def collect_account(
    ctx: Context,
    url: Annotated[str, Argument(help="URL of the band or label account.")],
    force: ForceOption = False,
    refresh: RefreshOption = False,
    max_requests: MaxRequestsOption = None,
    max_releases: MaxReleasesOption = None,
) -> None:
    """Collect an account's listing and every release on it.

    Re-running the same command continues an interrupted run; a finished one costs nothing.
    """
    fmt = resolve_format(ctx)

    async def handler(context: BandcampContext) -> BandcampReport:
        request = BandcampAccountRequest(
            url=url,
            force=force,
            refresh=refresh,
            store_raw_payloads=context.settings.bandcamp.store_raw_payloads,
        )
        with progress_for(fmt, console, "Releases") as progress:
            return await _use_case(context, progress).execute_account(request)

    report = run_with_bandcamp(
        handler, limits=RunLimits(max_units=max_releases, max_requests=max_requests)
    )
    _finish(report, fmt)


@app.command("artist")
def collect_artist(
    ctx: Context,
    name: Annotated[str, Argument(help="Artist name to search for on Bandcamp.")],
    force: ForceOption = False,
    refresh: RefreshOption = False,
    exact: ExactOption = False,
    account_url: AccountUrlOption = None,
    account_id: AccountIdOption = None,
    strict: StrictOption = False,
    with_features: WithFeaturesOption = False,
    max_requests: MaxRequestsOption = None,
    max_releases: MaxReleasesOption = None,
) -> None:
    """Collect every release found for an artist name, across its account and other pages.

    Re-running continues an interrupted run; a finished one only repeats the name search.
    """
    fmt = resolve_format(ctx)
    if strict and with_features:
        raise typer.BadParameter("--strict and --with-features are mutually exclusive")

    async def handler(context: BandcampContext) -> BandcampReport:
        request = BandcampArtistRequest(
            name=name,
            force=force,
            refresh=refresh,
            store_raw_payloads=context.settings.bandcamp.store_raw_payloads,
            exact=exact,
            account_url=account_url,
            account_id=account_id,
            strict=strict,
            with_features=with_features,
        )
        with progress_for(fmt, console, "Releases") as progress:
            return await _use_case(context, progress).execute_artist(request)

    report = run_with_bandcamp(
        handler, limits=RunLimits(max_units=max_releases, max_requests=max_requests)
    )
    _finish(report, fmt)


@app.command("label")
def collect_label(
    ctx: Context,
    name: Annotated[str, Argument(help="Label name to search for on Bandcamp.")],
    force: ForceOption = False,
    refresh: RefreshOption = False,
    exact: ExactOption = False,
    account_url: AccountUrlOption = None,
    account_id: AccountIdOption = None,
    max_requests: MaxRequestsOption = None,
    max_releases: MaxReleasesOption = None,
) -> None:
    """Collect all releases of a label account found by name."""
    fmt = resolve_format(ctx)

    async def handler(context: BandcampContext) -> BandcampReport:
        request = BandcampLabelRequest(
            name=name,
            force=force,
            refresh=refresh,
            store_raw_payloads=context.settings.bandcamp.store_raw_payloads,
            exact=exact,
            account_url=account_url,
            account_id=account_id,
        )
        with progress_for(fmt, console, "Releases") as progress:
            return await _use_case(context, progress).execute_label(request)

    report = run_with_bandcamp(
        handler, limits=RunLimits(max_units=max_releases, max_requests=max_requests)
    )
    _finish(report, fmt)


@app.command("release")
def collect_release(
    ctx: Context,
    url: Annotated[str, Argument(help="URL of one album or track.")],
) -> None:
    """Collect a single release."""
    fmt = resolve_format(ctx)

    async def handler(context: BandcampContext) -> BandcampReport:
        request = BandcampReleaseRequest(
            url=url, store_raw_payloads=context.settings.bandcamp.store_raw_payloads
        )
        with progress_for(fmt, console, "Releases") as progress:
            return await _use_case(context, progress).execute_release(request)

    _finish(run_with_bandcamp(handler), fmt)


def _use_case(
    context: BandcampContext, progress: ProgressReporter | None = None
) -> ScrapeBandcampUseCase:
    return ScrapeBandcampUseCase(
        context.fetcher,
        context.parser,
        context.uow_factory,
        stop=context.stop,
        progress=progress,
    )


def _finish(report: BandcampReport, fmt: OutputFormat) -> None:
    render_output(report.as_dict(), fmt, text_render=lambda: render_report(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)
