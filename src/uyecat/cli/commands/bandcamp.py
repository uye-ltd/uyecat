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
from uyecat.cli.presentation.bandcamp import render_report
from uyecat.cli.runner import resolve_format, run_with_bandcamp
from uyecat.core.container import BandcampContext
from uyecat.domain.models import TaskStatus
from uyecat.utils.output import OutputFormat, render_output

app = Typer(
    help=(
        "Collect Bandcamp accounts and releases into the `bandcamp` schema. "
        "An account run reads the account, its listing page by page, then the releases; "
        "a release run reads one album or track URL."
    )
)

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
        return await _use_case(context).execute_account(request)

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
    max_requests: MaxRequestsOption = None,
    max_releases: MaxReleasesOption = None,
) -> None:
    """Collect every release found for an artist name, across its account and other pages.

    Re-running continues an interrupted run; a finished one only repeats the name search.
    """
    fmt = resolve_format(ctx)

    async def handler(context: BandcampContext) -> BandcampReport:
        request = BandcampArtistRequest(
            name=name,
            force=force,
            refresh=refresh,
            store_raw_payloads=context.settings.bandcamp.store_raw_payloads,
        )
        return await _use_case(context).execute_artist(request)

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
        )
        return await _use_case(context).execute_label(request)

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
        return await _use_case(context).execute_release(request)

    _finish(run_with_bandcamp(handler), fmt)


def _use_case(context: BandcampContext) -> ScrapeBandcampUseCase:
    return ScrapeBandcampUseCase(
        context.fetcher, context.parser, context.uow_factory, stop=context.stop
    )


def _finish(report: BandcampReport, fmt: OutputFormat) -> None:
    render_output(report.as_dict(), fmt, text_render=lambda: render_report(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)
