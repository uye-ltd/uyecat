"""Browse and resume the task records stored in the local database."""

from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import typer
from rich.table import Table
from typer import Argument, Context, Option, Typer

from spotify_scraper.application.deepen import DeepenReport, DeepenRequest, DeepenUseCase
from spotify_scraper.application.dto import ScrapeReport, ScrapeRequest
from spotify_scraper.application.queries import (
    ListTasksUseCase,
    ShowTaskUseCase,
    TaskPage,
)
from spotify_scraper.application.scan_library import (
    LibrarySource,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from spotify_scraper.application.scrape_artist import ScrapeArtistUseCase
from spotify_scraper.application.scrape_label import LabelReport, LabelRequest, ScrapeLabelUseCase
from spotify_scraper.cli.commands.library import _render as render_scan
from spotify_scraper.cli.commands.library import _render_deepen
from spotify_scraper.cli.commands.scrape import _render_label, _render_report
from spotify_scraper.cli.commands.show import _render_task, _task_payload
from spotify_scraper.cli.progress import progress_for
from spotify_scraper.cli.runner import resolve_format, run_with_context
from spotify_scraper.core.container import AppContext, AuthMode
from spotify_scraper.domain.errors import ScraperError
from spotify_scraper.domain.models import (
    AlbumGroup,
    DeepScope,
    ScrapeTask,
    TaskKind,
    TaskListFilter,
    TaskStatus,
    TaskSummary,
)
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.output import render_output

app = Typer(help="Browse and resume local scraping tasks.")
console = get_console()


class TaskResumeError(ScraperError):
    """A stored task cannot safely be resumed."""


@app.command("list")
def list_tasks(
    ctx: Context,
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
    """List tasks, newest first."""
    fmt = resolve_format(ctx)
    filters = TaskListFilter(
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
        "tasks": [_task_payload(task) for task in page.tasks],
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
            "task": _task_payload(summary.task),
            "entity_counts": summary.entity_counts,
            "children": [_task_payload(child) for child in summary.children],
        },
        fmt,
        text_render=lambda: _render_task(summary),
    )


@app.command("resume")
def resume_task(  # noqa: C901
    ctx: Context,
    task_id: Annotated[UUID, Argument(help="Incomplete task id.")],
    force: Annotated[bool, Option("--force", help="Resume a task marked running.")] = False,
) -> None:
    """Resume the same task, retaining its UUID and previously recorded work."""
    task = run_with_context(lambda context: _get_resumable_task(context, task_id, force))
    fmt = resolve_format(ctx)

    if task.kind in _LIBRARY_KINDS:
        source = LibrarySource(str(task.params["source"]))
        scopes = list(source.scopes)
        if bool(task.params.get("owned_only")):
            scopes.append("user-read-private")

        async def library_handler(context: AppContext) -> ScanReport:
            request = _scan_request(task, context)
            with progress_for(fmt, console, "Items") as progress:
                return await ScanLibraryUseCase(
                    context.library,
                    context.uow_factory,
                    catalog=context.gateway,
                    stop=context.stop,
                    progress=progress,
                ).execute(request, existing_task=task)

        scan_report = run_with_context(library_handler, auth=AuthMode.user, scopes=scopes)
        render_output(scan_report.as_dict(), fmt, text_render=lambda: render_scan(scan_report))
        _exit_if_failed(scan_report.status)
        return
    if task.kind is TaskKind.deepen:

        async def deepen_handler(context: AppContext) -> DeepenReport:
            request = _deepen_request(task, context)
            with progress_for(fmt, console, "Artists") as progress:
                return await DeepenUseCase(
                    ScrapeArtistUseCase(context.gateway, context.uow_factory),
                    context.uow_factory,
                    stop=context.stop,
                    progress=progress,
                ).execute(request, existing_task=task)

        deepen_report = run_with_context(deepen_handler, auth=AuthMode.user)
        render_output(
            deepen_report.as_dict(), fmt, text_render=lambda: _render_deepen(deepen_report)
        )
        _exit_if_failed(deepen_report.status)
        return
    if task.kind is TaskKind.label:

        async def label_handler(context: AppContext) -> LabelReport:
            if not context.settings.api.allow_undocumented:
                raise TaskResumeError(
                    "resuming a label task requires SPOTIFY_SCRAPER_ALLOW_UNDOCUMENTED=true"
                )
            request = _label_request(task)
            with progress_for(fmt, console, "Candidates") as progress:
                return await ScrapeLabelUseCase(
                    context.gateway,
                    context.uow_factory,
                    stop=context.stop,
                    progress=progress,
                ).execute(request, existing_task=task)

        label_report = run_with_context(label_handler)
        render_output(label_report.as_dict(), fmt, text_render=lambda: _render_label(label_report))
        _exit_if_failed(label_report.status)
        return
    if task.kind is TaskKind.artist_catalog:

        async def artist_handler(context: AppContext) -> ScrapeReport:
            request = _artist_request(task, context)
            with progress_for(fmt, console, "Releases") as progress:
                return await ScrapeArtistUseCase(
                    context.gateway,
                    context.uow_factory,
                    progress=progress,
                ).execute(request, existing_task=task)

        artist_report = run_with_context(artist_handler)
        render_output(
            artist_report.as_dict(), fmt, text_render=lambda: _render_report(artist_report)
        )
        _exit_if_failed(artist_report.status)
        return
    raise TaskResumeError(f"task kind {task.kind.value} cannot be resumed")  # pragma: no cover


def _exit_if_failed(status: TaskStatus) -> None:
    if status is TaskStatus.failed:
        raise typer.Exit(1)


async def _get_task(context: AppContext, task_id: UUID) -> ScrapeTask:
    summary = await ShowTaskUseCase(context.uow_factory).execute(task_id)
    return summary.task


async def _get_resumable_task(context: AppContext, task_id: UUID, force: bool) -> ScrapeTask:
    task = await _get_task(context, task_id)
    _check_resumable(task, force)
    return task


def _check_resumable(task: ScrapeTask, force: bool) -> None:
    if task.status is TaskStatus.succeeded:
        raise TaskResumeError(f"task {task.id} already succeeded")
    if task.status is TaskStatus.running and not force:
        raise TaskResumeError(
            f"task {task.id} is running; use --force only if that run has stopped"
        )
    if bool(task.params.get("dry_run")):
        raise TaskResumeError(f"task {task.id} was a dry run and cannot be resumed")


def _artist_request(task: ScrapeTask, context: AppContext) -> ScrapeRequest:
    params = task.params
    return ScrapeRequest(
        reference=_string(params, "reference", task.target),
        market=_optional_string(params, "market", context.settings.scrape.market),
        include_groups=_groups(params, context.settings.scrape.album_groups),
        fetch_tracks=_boolean(params, "fetch_tracks", context.settings.scrape.fetch_tracks),
        fetch_full_tracks=_boolean(
            params, "fetch_full_tracks", context.settings.scrape.fetch_full_tracks
        ),
        store_raw_payloads=_boolean(
            params, "store_raw_payloads", context.settings.scrape.store_raw_payloads
        ),
    )


def _label_request(task: ScrapeTask) -> LabelRequest:
    params = task.params
    years = params.get("years")
    if years is not None and (not isinstance(years, list) or len(years) != _YEAR_RANGE_SIZE):
        raise TaskResumeError(f"task {task.id} has invalid label years")
    return LabelRequest(
        label=_string(params, "label", task.target),
        exact=_boolean(params, "exact", False),
        years=(int(years[0]), int(years[1])) if years else None,
        market=_optional_string(params, "market", None),
        fetch_tracks=_boolean(params, "fetch_tracks", True),
        fetch_full_tracks=_boolean(params, "fetch_full_tracks", True),
        store_raw_payloads=_boolean(params, "store_raw_payloads", True),
    )


def _scan_request(task: ScrapeTask, context: AppContext) -> ScanRequest:
    params = task.params
    return ScanRequest(
        source=LibrarySource(_string(params, "source", None)),
        target=_optional_string(params, "target", task.target),
        owned_only=_boolean(params, "owned_only", False),
        force=_boolean(params, "force", False),
        market=_optional_string(params, "market", context.settings.scrape.market),
        store_raw_payloads=_boolean(
            params, "store_raw_payloads", context.settings.scrape.store_raw_payloads
        ),
        fetch_album_tracks=_boolean(
            params, "fetch_album_tracks", context.settings.scrape.fetch_tracks
        ),
    )


def _deepen_request(task: ScrapeTask, context: AppContext) -> DeepenRequest:
    params = task.params
    sources = params.get("sources")
    if not isinstance(sources, list):
        raise TaskResumeError(f"task {task.id} has no deepen sources")
    return DeepenRequest(
        sources=tuple(TaskKind(value) for value in sources),
        scope=DeepScope(_string(params, "scope", None)),
        stale_after=timedelta(days=int(params.get("stale_after_days", 30))),
        market=_optional_string(params, "market", context.settings.scrape.market),
        include_groups=_groups(params, context.settings.scrape.album_groups),
        fetch_tracks=_boolean(params, "fetch_tracks", context.settings.scrape.fetch_tracks),
        fetch_full_tracks=_boolean(params, "fetch_full_tracks", False),
        store_raw_payloads=_boolean(
            params, "store_raw_payloads", context.settings.scrape.store_raw_payloads
        ),
    )


def _groups(params: dict[str, Any], fallback: tuple[AlbumGroup, ...]) -> tuple[AlbumGroup, ...]:
    raw = params.get("include_groups")
    if raw is None:
        return fallback
    if not isinstance(raw, list):
        raise TaskResumeError("task has invalid include_groups")
    return tuple(AlbumGroup(value) for value in raw)


def _string(params: dict[str, Any], name: str, fallback: str | None) -> str:
    value = params.get(name, fallback)
    if not isinstance(value, str) or not value:
        raise TaskResumeError(f"task has no valid {name}")
    return value


def _optional_string(params: dict[str, Any], name: str, fallback: str | None) -> str | None:
    value = params.get(name, fallback)
    if value is not None and not isinstance(value, str):
        raise TaskResumeError(f"task has invalid {name}")
    return value


def _boolean(params: dict[str, Any], name: str, fallback: bool) -> bool:
    value = params.get(name, fallback)
    if not isinstance(value, bool):
        raise TaskResumeError(f"task has invalid {name}")
    return value


def _render_list(page: TaskPage) -> None:
    if not page.tasks:
        console.print("[warning]No matching tasks.[/warning]")
        return
    table = Table(title=f"Tasks ({page.total} matching)")
    for column in ("id", "started", "kind", "target", "status", "counters"):
        table.add_column(column)
    for task in page.tasks:
        counters = (
            ", ".join(f"{key}={value}" for key, value in sorted(task.counters.items()) if value)
            or "—"
        )
        table.add_row(
            str(task.id),
            task.started_at.isoformat(timespec="seconds"),
            task.kind.value,
            task.target or "—",
            task.status.value,
            counters,
        )
    console.print(table)


_LIBRARY_KINDS = frozenset(
    {
        TaskKind.followed_artists,
        TaskKind.saved_tracks,
        TaskKind.saved_albums,
        TaskKind.my_playlists,
        TaskKind.playlist,
    }
)
_YEAR_RANGE_SIZE = 2
