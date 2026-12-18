from typing import Annotated

import typer
from typer import Argument, Context, Option, Typer

from spotify_scraper.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampReleaseRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from spotify_scraper.app.stop import RunLimits
from spotify_scraper.cli.presentation.bandcamp import render_report
from spotify_scraper.cli.runner import resolve_format, run_with_bandcamp
from spotify_scraper.core.container import BandcampContext
from spotify_scraper.domain.models import TaskStatus
from spotify_scraper.utils.output import OutputFormat, render_output

app = Typer(
    help=(
        "Collect Bandcamp accounts and releases into the `bandcamp` schema. "
        "Scaffold only: collection awaits Bandcamp's permission, so these commands fail "
        "until an implementation is plugged in (docs/bandcamp.md)."
    )
)

ForceOption = Annotated[
    bool,
    Option("--force", help="Restart the listing and refetch every listed release."),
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
            store_raw_payloads=context.settings.bandcamp.store_raw_payloads,
        )
        return await _use_case(context).execute_account(request)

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
