"""Browse and resume the task records stored in the local database."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

import typer
from rich.markup import escape
from rich.table import Table
from typer import Argument, Context, Option, Typer

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
    ScrapeDiscogsUseCase,
)
from uyecat.domain.models import (
    TaskKind,
    TaskListFilter,
    TaskSource,
    TaskStatus,
    TaskSummary,
)
from uyemanager.app.queries import (
    ListTasksUseCase,
    ShowTaskUseCase,
    TaskPage,
)
from uyemanager.app.resume import (
    AnyResumeSpec,
    BandcampResumeSpec,
    DiscogsResumeSpec,
    ResumeReport,
    ResumeSpec,
    ResumeTaskUseCase,
    prepare_resume,
)
from uyemanager.cli.presentation.reports import (
    render_resume,
)
from uyemanager.cli.presentation.show import (
    render_task,
    task_payload,
)
from uyemanager.cli.progress import (
    progress_for,
)
from uyemanager.cli.runner import (
    resolve_format,
    run_with_bandcamp,
    run_with_context,
    run_with_discogs,
)
from uyemanager.core.container import (
    AppContext,
    AuthMode,
    BandcampContext,
    DiscogsContext,
)
from uyemanager.core.settings import (
    settings_for_market,
)
from uyemanager.utils.console import (
    get_console,
)
from uyemanager.utils.output import (
    OutputFormat,
    render_output,
)

app = Typer(help="Browse and resume local scraping tasks.")
console = get_console()


@app.command("list")
def list_tasks(
    ctx: Context,
    source: Annotated[
        list[TaskSource] | None, Option("--source", help="Source to include. Repeatable.")
    ] = None,
    status: Annotated[
        list[TaskStatus] | None, Option("--status", help="Status to include. Repeatable.")
    ] = None,
    kind: Annotated[
        list[TaskKind] | None, Option("--kind", help="Task kind to include. Repeatable.")
    ] = None,
    target: Annotated[
        str | None, Option("--target", help="Case-insensitive target substring.")
    ] = None,
    since: Annotated[
        datetime | None, Option("--since", help="Started at or after this ISO-8601 timestamp.")
    ] = None,
    until: Annotated[
        datetime | None, Option("--until", help="Started at or before this ISO-8601 timestamp.")
    ] = None,
    limit: Annotated[int, Option("--limit", "-n", min=1, help="Maximum tasks to return.")] = 20,
    offset: Annotated[int, Option("--offset", min=0, help="Number of matching tasks to skip.")] = 0,
) -> None:
    """List tasks of every source, newest first."""
    fmt = resolve_format(ctx)
    filters = TaskListFilter(
        sources=tuple(source or ()),
        statuses=tuple(status or ()),
        kinds=tuple(kind or ()),
        target=target,
        since=since,
        until=until,
    )

    async def handler(context: AppContext) -> TaskPage:
        return await ListTasksUseCase(context.uow_factory).execute(
            filters, limit=limit, offset=offset
        )

    page = run_with_context(handler)
    payload = {
        "tasks": [task_payload(task) for task in page.tasks],
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
    }
    render_output(payload, fmt, text_render=lambda: _render_list(page))


@app.command("show")
def show_task(
    ctx: Context,
    task_id: Annotated[UUID, Argument(help="Task id.")],
) -> None:
    """Print one task and its linked entities."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> TaskSummary:
        return await ShowTaskUseCase(context.uow_factory).execute(task_id)

    summary = run_with_context(handler)
    render_output(
        {
            "task": task_payload(summary.task),
            "entity_counts": summary.entity_counts,
            "children": [task_payload(child) for child in summary.children],
        },
        fmt,
        text_render=lambda: render_task(summary),
    )


@app.command("resume")
def resume_task(
    ctx: Context,
    task_id: Annotated[UUID, Argument(help="Incomplete task id.")],
    force: Annotated[bool, Option("--force", help="Resume a task marked running.")] = False,
) -> None:
    """Continue an incomplete task under the same id.

    Only the credentials of the task's own source are needed.
    """
    fmt = resolve_format(ctx)

    async def prepare(context: AppContext) -> AnyResumeSpec:
        scrape = context.settings.scrape
        return await prepare_resume(
            context.uow_factory,
            task_id,
            force,
            ScrapeRequest(
                reference="",
                market=scrape.market,
                include_groups=scrape.album_groups,
                fetch_tracks=scrape.fetch_tracks,
                fetch_full_tracks=scrape.fetch_full_tracks,
                store_raw_payloads=scrape.store_raw_payloads,
            ),
        )

    spec = run_with_context(prepare)
    report = _resume(spec, fmt)
    render_output(report.as_dict(), fmt, text_render=lambda: render_resume(report))
    if report.status is TaskStatus.failed:
        raise typer.Exit(1)


def _resume(spec: AnyResumeSpec, fmt: OutputFormat) -> ResumeReport:
    if isinstance(spec, DiscogsResumeSpec):
        return _resume_discogs(spec)
    if isinstance(spec, BandcampResumeSpec):
        return _resume_bandcamp(spec, fmt)
    return _resume_spotify(spec, fmt)


def _resume_discogs(spec: DiscogsResumeSpec) -> DiscogsReport:
    async def handler(context: DiscogsContext) -> DiscogsReport:
        use_case = ScrapeDiscogsUseCase(context.gateway, context.uow_factory, stop=context.stop)
        return await use_case.execute(spec.request, existing_task=spec.task)

    return run_with_discogs(handler)


def _resume_bandcamp(spec: BandcampResumeSpec, fmt: OutputFormat) -> BandcampReport:
    async def handler(context: BandcampContext) -> BandcampReport:
        with progress_for(fmt, "Releases") as progress:
            use_case = ScrapeBandcampUseCase(
                context.fetcher,
                context.parser,
                context.uow_factory,
                stop=context.stop,
                progress=progress,
            )
            if isinstance(spec.request, BandcampAccountRequest):
                return await use_case.execute_account(spec.request, existing_task=spec.task)
            if isinstance(spec.request, BandcampArtistRequest):
                return await use_case.execute_artist(spec.request, existing_task=spec.task)
            if isinstance(spec.request, BandcampLabelRequest):
                return await use_case.execute_label(spec.request, existing_task=spec.task)
            return await use_case.execute_release(spec.request, existing_task=spec.task)

    return run_with_bandcamp(handler)


def _resume_spotify(spec: ResumeSpec, fmt: OutputFormat) -> ResumeReport:
    async def handler(context: AppContext) -> ResumeReport:
        with progress_for(fmt, "Items") as progress:
            return await ResumeTaskUseCase(
                context.gateway,
                context.library,
                context.uow_factory,
                parse_reference=context.parse_reference,
                stop=context.stop,
                progress=progress,
                allow_undocumented=context.settings.api.allow_undocumented,
                rates=context.read_rates,
            ).execute(spec)

    return run_with_context(
        handler,
        auth=AuthMode.user if spec.user_auth else AuthMode.app,
        scopes=spec.scopes,
        settings=settings_for_market(spec.request.market),
    )


def _render_list(page: TaskPage) -> None:
    if not page.tasks:
        console.print("[warning]No matching tasks.[/warning]")
        return
    table = Table(title=f"Tasks ({page.total} matching)")
    for column in ("id", "started", "source", "kind", "target", "status", "counters"):
        table.add_column(column)
    for task in page.tasks:
        counters = (
            ", ".join(f"{key}={value}" for key, value in sorted(task.counters.items()) if value)
            or "—"
        )
        table.add_row(
            str(task.id),
            task.started_at.isoformat(timespec="seconds"),
            task.source.value,
            task.kind.value,
            escape(task.target or "—"),
            task.status.value,
            counters,
        )
    console.print(table)
