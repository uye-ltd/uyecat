"""Presentation of catalog reports."""

from typing import Any

from rich.markup import escape
from rich.table import Table

from uyecat.app.bandcamp_search import (
    ARTIST_RELEASES_PARAM,
)
from uyecat.domain.models import (
    ScrapeTask,
    TaskSummary,
)
from uyemanager.app.queries import (
    ArtistView,
    StatsView,
)
from uyemanager.utils.console import (
    get_console,
)

console = get_console()
DASH = "—"


def shown_params(task: ScrapeTask) -> dict[str, Any]:
    """Return the params to print: cached search hits are only counted, not listed."""
    params = dict(task.params)
    hits = params.get(ARTIST_RELEASES_PARAM)
    if isinstance(hits, list):
        params[ARTIST_RELEASES_PARAM] = len(hits)
    return params


def task_payload(task: ScrapeTask) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "source": task.source.value,
        "kind": task.kind.value,
        "target": task.target,
        "params": shown_params(task),
        "parent_id": str(task.parent_id) if task.parent_id else None,
        "status": task.status.value,
        "started_at": task.started_at.isoformat(),
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "counters": task.counters,
        "attempt_counters": task.attempt_counters,
        "error": task.error,
    }


def blank(value: object) -> str:
    return DASH if value is None else str(value)


def render_artist(view: ArtistView) -> None:
    artist = view.artist
    header = Table(title=f"{escape(artist.name)} ({artist.source_id.value})", show_header=False)
    header.add_row("popularity", blank(artist.popularity))
    header.add_row("followers", blank(artist.followers_total))
    header.add_row("genres", escape(", ".join(artist.genres)) or DASH)
    header.add_row("releases", str(len(view.releases)))
    header.add_row("tasks", render_task_count(view))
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
            escape(release.name),
            f"{release.tracks_stored}/{release.total_tracks}",
        )
    console.print(table)


def render_task_count(view: ArtistView) -> str:
    if not view.tasks:
        return "0"
    latest = max(task.started_at for task in view.tasks)
    return f"{len(view.tasks)} (last {latest.isoformat(timespec='seconds')})"


def render_stats(view: StatsView) -> None:
    counts = Table(title="Row counts")
    counts.add_column("table")
    counts.add_column("rows", justify="right")
    for name, total in view.counts.items():
        counts.add_row(name, str(total))
    console.print(counts)

    if not view.recent_tasks:
        return
    tasks = Table(title="Recent tasks")
    for column in ("started", "source", "kind", "target", "status", "albums", "tracks"):
        tasks.add_column(column)
    for task in view.recent_tasks:
        tasks.add_row(
            task.started_at.isoformat(timespec="seconds"),
            task.source.value,
            task.kind.value,
            escape(blank(task.target)),
            task.status.value,
            str(task.counters.get("albums", 0)),
            str(task.counters.get("tracks", 0)),
        )
    console.print(tasks)


def task_row(task: ScrapeTask, indent: str = "") -> tuple[str, str, str, str, str]:
    counters = ", ".join(f"{k}={v}" for k, v in sorted(task.counters.items()) if v) or DASH
    return (
        task.started_at.isoformat(timespec="seconds"),
        f"{indent}{task.kind.value}",
        escape(blank(task.target)),
        task.status.value,
        counters,
    )


def render_task(summary: TaskSummary) -> None:
    task = summary.task
    header = Table(title=f"{task.kind.value} {task.id}", show_header=False)
    header.add_row("source", task.source.value)
    header.add_row("status", task.status.value)
    header.add_row("target", escape(blank(task.target)))
    header.add_row("started", task.started_at.isoformat(timespec="seconds"))
    header.add_row(
        "finished",
        task.finished_at.isoformat(timespec="seconds") if task.finished_at else DASH,
    )
    for key, value in sorted(shown_params(task).items()):
        header.add_row(f"param.{key}", escape(blank(value)))
    for key, value in sorted(task.counters.items()):
        header.add_row(f"counter.{key}", str(value))
    for key, value in sorted(task.attempt_counters.items()):
        header.add_row(f"attempt.{key}", str(value))
    if task.error:
        header.add_row("error", f"[danger]{escape(task.error)}[/danger]")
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
            children.add_row(*task_row(child)[:4])
        console.print(children)
