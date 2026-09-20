from typing import Annotated, Any
from uuid import UUID

from rich.table import Table
from typer import Argument, Context, Option, Typer

from spotify_scraper.application.queries import (
    ArtistView,
    ListTasksUseCase,
    ShowArtistUseCase,
    ShowTaskUseCase,
    StatsUseCase,
    StatsView,
    TaskTree,
)
from spotify_scraper.cli.runner import resolve_format, run_with_context
from spotify_scraper.core.container import AppContext
from spotify_scraper.domain.models import ScrapeTask, TaskSummary
from spotify_scraper.utils.console import get_console
from spotify_scraper.utils.output import render_output

app = Typer(help="Inspect what the local database already holds.")
console = get_console()

DASH = "—"


@app.command("artist")
def show_artist(
    ctx: Context,
    reference: Annotated[str, Argument(help="Spotify artist ID, URI, URL, or stored name.")],
) -> None:
    """Print a stored artist with its releases and the tasks that found it."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> ArtistView:
        return await ShowArtistUseCase(context.uow_factory).execute(reference)

    view = run_with_context(handler)
    payload = {
        "artist": {
            "id": view.artist.id,
            "spotify_id": view.artist.source_id.value,
            "name": view.artist.name,
            "popularity": view.artist.popularity,
            "followers_total": view.artist.followers_total,
            "genres": list(view.artist.genres),
        },
        "releases": [
            {
                "album_id": release.album_id,
                "spotify_id": release.album_source_id,
                "name": release.name,
                "album_type": release.album_type.value,
                "album_group": release.album_group.value,
                "release_date": release.release_date.isoformat() if release.release_date else None,
                "total_tracks": release.total_tracks,
                "tracks_stored": release.tracks_stored,
            }
            for release in view.releases
        ],
        "tasks": [_task_payload(task) for task in view.tasks],
    }
    render_output(payload, fmt, text_render=lambda: _render_artist(view))


@app.command("stats")
def show_stats(
    ctx: Context,
    tasks: Annotated[int, Option("--tasks", "-t", min=0, help="Recent tasks to list.")] = 5,
) -> None:
    """Print row counts per table and the most recent scrape tasks."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> StatsView:
        return await StatsUseCase(context.uow_factory).execute(tasks)

    view = run_with_context(handler)
    payload = {
        "counts": view.counts,
        "recent_tasks": [_task_payload(task) for task in view.recent_tasks],
    }
    render_output(payload, fmt, text_render=lambda: _render_stats(view))


@app.command("tasks")
def show_tasks(
    ctx: Context,
    limit: Annotated[int, Option("--limit", "-n", min=1, help="Recent tasks to list.")] = 20,
) -> None:
    """Print recent tasks as a tree, with the subtasks each one spawned."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> TaskTree:
        return await ListTasksUseCase(context.uow_factory).execute(limit)

    tree = run_with_context(handler)
    payload = [
        {**_task_payload(task), "children": [_task_payload(child) for child in children]}
        for task, children in tree.roots
    ]
    render_output(payload, fmt, text_render=lambda: _render_tree(tree))


@app.command("task")
def show_task(
    ctx: Context,
    task_id: Annotated[UUID, Argument(help="Task id, as printed by `scrape` or `show stats`.")],
) -> None:
    """Print one task and how many entities of each type it is linked to."""
    fmt = resolve_format(ctx)

    async def handler(context: AppContext) -> TaskSummary:
        return await ShowTaskUseCase(context.uow_factory).execute(task_id)

    summary = run_with_context(handler)
    payload = {
        "task": _task_payload(summary.task),
        "entity_counts": summary.entity_counts,
        "children": [_task_payload(child) for child in summary.children],
    }
    render_output(payload, fmt, text_render=lambda: _render_task(summary))


def _task_payload(task: ScrapeTask) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "kind": task.kind.value,
        "target": task.target,
        "params": task.params,
        "parent_id": str(task.parent_id) if task.parent_id else None,
        "status": task.status.value,
        "started_at": task.started_at.isoformat(),
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "counters": task.counters,
        "error": task.error,
    }


def _blank(value: object) -> str:
    return DASH if value is None else str(value)


def _render_artist(view: ArtistView) -> None:
    artist = view.artist
    header = Table(title=f"{artist.name} ({artist.source_id.value})", show_header=False)
    header.add_row("popularity", _blank(artist.popularity))
    header.add_row("followers", _blank(artist.followers_total))
    header.add_row("genres", ", ".join(artist.genres) or DASH)
    header.add_row("releases", str(len(view.releases)))
    header.add_row("tasks", _render_task_count(view))
    console.print(header)

    if not view.releases:
        return
    table = Table(title="Releases")
    for column in ("release date", "group", "type", "name", "tracks"):
        table.add_column(column)
    for release in view.releases:
        table.add_row(
            release.release_date.isoformat() if release.release_date else DASH,
            release.album_group.value,
            release.album_type.value,
            release.name,
            f"{release.tracks_stored}/{release.total_tracks}",
        )
    console.print(table)


def _render_task_count(view: ArtistView) -> str:
    if not view.tasks:
        return "0"
    latest = max(task.started_at for task in view.tasks)
    return f"{len(view.tasks)} (last {latest.isoformat(timespec='seconds')})"


def _render_stats(view: StatsView) -> None:
    counts = Table(title="Row counts")
    counts.add_column("table")
    counts.add_column("rows", justify="right")
    for name, total in view.counts.items():
        counts.add_row(name, str(total))
    console.print(counts)

    if not view.recent_tasks:
        return
    tasks = Table(title="Recent tasks")
    for column in ("started", "kind", "target", "status", "albums", "tracks"):
        tasks.add_column(column)
    for task in view.recent_tasks:
        tasks.add_row(
            task.started_at.isoformat(timespec="seconds"),
            task.kind.value,
            _blank(task.target),
            task.status.value,
            str(task.counters.get("albums", 0)),
            str(task.counters.get("tracks", 0)),
        )
    console.print(tasks)


def _render_tree(tree: TaskTree) -> None:
    if not tree.roots:
        console.print("[warning]No tasks yet.[/warning]")
        return
    table = Table(title="Tasks")
    for column in ("started", "kind", "target", "status", "counters"):
        table.add_column(column)
    for task, children in tree.roots:
        table.add_row(*_task_row(task))
        for child in children:
            table.add_row(*_task_row(child, indent="  └ "))
    console.print(table)


def _task_row(task: ScrapeTask, indent: str = "") -> tuple[str, str, str, str, str]:
    counters = ", ".join(f"{k}={v}" for k, v in sorted(task.counters.items()) if v) or DASH
    return (
        task.started_at.isoformat(timespec="seconds"),
        f"{indent}{task.kind.value}",
        _blank(task.target),
        task.status.value,
        counters,
    )


def _render_task(summary: TaskSummary) -> None:
    task = summary.task
    header = Table(title=f"{task.kind.value} {task.id}", show_header=False)
    header.add_row("status", task.status.value)
    header.add_row("target", _blank(task.target))
    header.add_row("started", task.started_at.isoformat(timespec="seconds"))
    header.add_row(
        "finished",
        task.finished_at.isoformat(timespec="seconds") if task.finished_at else DASH,
    )
    for key, value in sorted(task.params.items()):
        header.add_row(f"param.{key}", _blank(value))
    for key, value in sorted(task.counters.items()):
        header.add_row(f"counter.{key}", str(value))
    if task.error:
        header.add_row("error", f"[danger]{task.error}[/danger]")
    console.print(header)

    linked = Table(title="Linked entities")
    linked.add_column("entity type")
    linked.add_column("count", justify="right")
    for entity_type, total in sorted(summary.entity_counts.items()):
        linked.add_row(entity_type, str(total))
    console.print(linked)

    if summary.children:
        children = Table(title="Subtasks")
        for column in ("started", "kind", "target", "status"):
            children.add_column(column)
        for child in summary.children:
            children.add_row(*_task_row(child)[:4])
        console.print(children)
