from typing import Annotated

import typer
from typer import Argument, Context, Option, Typer

from uyecat.app.scrape_discogs import (
    DiscogsReport,
    DiscogsRequest,
    ScrapeDiscogsUseCase,
)
from uyecat.app.stop import (
    RunLimits,
)
from uyecat.domain.discogs import (
    DiscogsSearchHit,
    DiscogsTarget,
)
from uyecat.domain.models import (
    TaskStatus,
)
from uyemanager.cli.presentation.discogs import (
    render_hits,
    render_report,
)
from uyemanager.cli.runner import (
    resolve_format,
    run_with_discogs,
)
from uyemanager.core.container import (
    DiscogsContext,
)
from uyemanager.utils.output import (
    render_output,
)

app = Typer(help="Collect Discogs artists and labels into the `discogs` schema.")
search_app = Typer(help="Search Discogs live; nothing is stored. Needs a token.")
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


@search_app.command("artist")
def search_artist(
    ctx: Context,
    query: Annotated[str, Argument(help="Free-text artist name.")],
    limit: Annotated[int, Option("--limit", "-n", min=1, max=100)] = 10,
) -> None:
    """Search Discogs for artists and print the matching IDs."""
    _search(ctx, DiscogsTarget.artist, query, limit)


@search_app.command("label")
def search_label(
    ctx: Context,
    query: Annotated[str, Argument(help="Free-text label name.")],
    limit: Annotated[int, Option("--limit", "-n", min=1, max=100)] = 10,
) -> None:
    """Search Discogs for labels and print the matching IDs."""
    _search(ctx, DiscogsTarget.label, query, limit)


def _search(ctx: Context, kind: DiscogsTarget, query: str, limit: int) -> None:
    fmt = resolve_format(ctx)

    async def handler(context: DiscogsContext) -> list[DiscogsSearchHit]:
        return await context.gateway.search(kind, query, limit=limit)

    hits = run_with_discogs(handler)
    payload = [
        {"id": h.id, "kind": h.kind.value, "title": h.title, "year": h.year, "country": h.country}
        for h in hits
    ]
    render_output(payload, fmt, text_render=lambda: render_hits(hits))


@app.command("artist")
def collect_artist(
    ctx: Context,
    artist_id: Annotated[int, Argument(min=1, help="Discogs artist ID.")],
    force: ForceOption = False,
    refresh: RefreshOption = False,
    all_roles: Annotated[
        bool,
        Option(
            "--all-roles",
            help="Also collect appearances, track appearances and other non-Main roles.",
        ),
    ] = False,
    max_requests: MaxRequestsOption = None,
    max_releases: MaxReleasesOption = None,
) -> None:
    """Collect an artist's releases: masters expand to all their editions.

    Re-running continues an interrupted run, and a finished one costs nothing. After --force or
    --refresh it would start over: continue those with `task resume`.
    """
    _collect(
        ctx,
        DiscogsTarget.artist,
        artist_id,
        force=force,
        refresh=refresh,
        all_roles=all_roles,
        max_requests=max_requests,
        max_releases=max_releases,
    )


@app.command("label")
def collect_label(
    ctx: Context,
    label_id: Annotated[int, Argument(min=1, help="Discogs label ID.")],
    force: ForceOption = False,
    refresh: RefreshOption = False,
    max_requests: MaxRequestsOption = None,
    max_releases: MaxReleasesOption = None,
) -> None:
    """Collect a label's releases.

    Re-running continues an interrupted run, and a finished one costs nothing. After --force or
    --refresh it would start over: continue those with `task resume`.
    """
    _collect(
        ctx,
        DiscogsTarget.label,
        label_id,
        force=force,
        refresh=refresh,
        all_roles=True,
        max_requests=max_requests,
        max_releases=max_releases,
    )


def _collect(
    ctx: Context,
    target: DiscogsTarget,
    target_id: int,
    *,
    force: bool,
    refresh: bool,
    all_roles: bool,
    max_requests: int | None,
    max_releases: int | None,
) -> None:
    fmt = resolve_format(ctx)

    async def handler(context: DiscogsContext) -> DiscogsReport:
        request = DiscogsRequest(
            target_type=target,
            target_id=target_id,
            force=force,
            refresh=refresh,
            all_roles=all_roles,
            store_raw_payloads=context.settings.discogs.store_raw_payloads,
        )
        use_case = ScrapeDiscogsUseCase(context.gateway, context.uow_factory, stop=context.stop)
        return await use_case.execute(request)

    report = run_with_discogs(
        handler, limits=RunLimits(max_units=max_releases, max_requests=max_requests)
    )
    render_output(report.as_dict(), fmt, text_render=lambda: render_report(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)
