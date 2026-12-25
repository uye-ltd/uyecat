"""Turns the wish of a job into the tasks that fulfil it, for each source by itself. Pure.

Each step has the kind, target and params of a task, spelled as the use case of that task writes
them, so it is read back by the code that resumes tasks. ``docs/jobs.md`` has the table.

A run looks only for what is not stored yet, the first one too: Discogs and Bandcamp re-read their
listings (``refresh``), a Spotify walk passes over the albums stored in full (``fresh_since``).
The option ``refetch`` drops this for the first run of a job, never for its repeats.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.tasks import (
    FRESH_SINCE,
)
from uyecat.domain.labels import (
    normalize_label,
)
from uyecat.domain.models import (
    AlbumGroup,
    DeepScope,
    TaskKind,
    TaskSource,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    JobRequest,
    JobStep,
    OptionValue,
    Subject,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)

# Older than any stored album.
_EVER: Final = datetime.fromtimestamp(0, UTC).isoformat()

_LIBRARY_SCANS: Final[Mapping[Goal, tuple[TaskKind, str]]] = {
    Goal.followed_artists: (TaskKind.followed_artists, "artists"),
    Goal.own_playlists: (TaskKind.my_playlists, "playlists"),
    Goal.saved_albums: (TaskKind.saved_albums, "albums"),
    Goal.saved_tracks: (TaskKind.saved_tracks, "tracks"),
    Goal.playlist: (TaskKind.playlist, "playlists"),
}
# A playlist unchanged since another scan read it is skipped, so its artists are on record there.
_PLAYLIST_KINDS: Final = (TaskKind.my_playlists, TaskKind.playlist)


def plan(
    job_id: UUID,
    request: JobRequest,
    *,
    settings: ScanSettings,
    defaults: ScrapeRequest,
    repeated: bool = False,
) -> tuple[JobStep, ...]:
    """Plan a request that ``complete`` has checked.

    *defaults* are the market and the like from the configuration; *repeated* says that the job
    has run before.
    """
    steps: list[JobStep] = []
    for source in request.sources:
        options = dict(request.options.get(source, {}))
        if repeated:
            options["refetch"] = False
        if source is TaskSource.spotify:
            every_artist = repeated or bool(options["refetch"])
            stale_after_days = 0 if every_artist else settings.stale_after_days
            tasks = _spotify(request, options, defaults, stale_after_days)
        elif source is TaskSource.discogs:
            tasks = [_discogs(request.goal, options, request.subjects[source], defaults)]
        else:
            tasks = [_bandcamp(request.goal, options, request.subjects[source], defaults)]
        steps += (
            JobStep(
                job_id,
                source,
                sequence,
                kind,
                target,
                params,
                unit,
                # How many artists a list has is not known before it is read.
                large=kind is TaskKind.deepen,
            )
            for sequence, (kind, target, params, unit) in enumerate(tasks)
        )
    return tuple(steps)


type _Task = tuple[TaskKind, str | None, dict[str, Any], str]


def _spotify(
    request: JobRequest,
    options: Mapping[str, OptionValue],
    defaults: ScrapeRequest,
    stale_after_days: int,
) -> list[_Task]:
    subject = request.subjects.get(TaskSource.spotify)
    key = subject.key if subject else ""
    walk = {
        "market": defaults.market,
        "fetch_tracks": defaults.fetch_tracks,
        "fetch_full_tracks": bool(options.get("full_tracks")),
        "store_raw_payloads": defaults.store_raw_payloads,
        **({} if options["refetch"] else {FRESH_SINCE: _EVER}),
    }
    if request.goal in {Goal.artist_releases, Goal.artist_appearances}:
        groups = options.get("include_groups", tuple(AlbumGroup))
        params = {"reference": key, "include_groups": _listed(groups), **walk}
        return [(TaskKind.artist_catalog, key, params, "releases")]
    if request.goal is Goal.label_releases:
        return [_spotify_label(key, options, walk)]
    kind, unit = _LIBRARY_SCANS[request.goal]
    target = key if request.goal is Goal.playlist else None
    scan = {
        "source": kind.value,
        "market": defaults.market,
        "owned_only": request.goal is Goal.own_playlists,
        "force": options["refetch"],
        "store_raw_payloads": defaults.store_raw_payloads,
        "fetch_album_tracks": defaults.fetch_tracks,
    }
    tasks: list[_Task] = [(kind, target, scan, unit)]
    if request.depth is Depth.releases:
        deepen = {
            "sources": _listed(_PLAYLIST_KINDS if kind in _PLAYLIST_KINDS else (kind,)),
            "scope": options.get("scope", DeepScope.primary.value),
            "stale_after_days": stale_after_days,
            "include_groups": _listed(options["include_groups"]),
            **({"playlist_owner_id": key} if request.goal is Goal.own_playlists else {}),
            **({"playlist_id": key} if request.goal is Goal.playlist else {}),
            **walk,
        }
        tasks.append((TaskKind.deepen, None, deepen, "artists"))
    return tasks


def _spotify_label(
    label: str, options: Mapping[str, OptionValue], walk: Mapping[str, Any]
) -> _Task:
    exact, first = options["exact"], options["year_from"]
    params = {
        "label": label,
        "exact": exact,
        "years": [first, options["year_to"]] if first is not None else None,
        **walk,
    }
    return TaskKind.label, label if exact else normalize_label(label), params, "releases"


def _discogs(
    goal: Goal, options: Mapping[str, OptionValue], subject: Subject, defaults: ScrapeRequest
) -> _Task:
    kind = TaskKind.label if goal is Goal.label_releases else TaskKind.artist_catalog
    params = _listing(options, defaults) | {"all_roles": goal is Goal.artist_appearances}
    return kind, subject.key, params, "releases"


def _bandcamp(
    goal: Goal, options: Mapping[str, OptionValue], subject: Subject, defaults: ScrapeRequest
) -> _Task:
    if goal is Goal.bandcamp_release:
        raw = {"store_raw_payloads": defaults.store_raw_payloads}
        return TaskKind.release, subject.key, raw, "releases"
    params = _listing(options, defaults)
    if goal is Goal.bandcamp_account:
        return TaskKind.account, subject.key, params, "releases"
    # The account was confirmed; the name finds what the artist has on the pages of others.
    params["account_url"] = subject.key
    if goal is Goal.label_releases:
        return TaskKind.label, subject.name, params, "releases"
    params |= {
        "strict": bool(options.get("strict")),
        "with_features": goal is Goal.artist_appearances,
    }
    return TaskKind.artist, subject.name, params, "releases"


def _listing(options: Mapping[str, OptionValue], defaults: ScrapeRequest) -> dict[str, Any]:
    return {
        "force": options["refetch"],
        "refresh": not options["refetch"],
        "store_raw_payloads": defaults.store_raw_payloads,
    }


def _listed(values: OptionValue) -> list[str]:
    if not isinstance(values, tuple):  # pragma: no cover - `complete` lets nothing else through
        raise TypeError(f"not a list of choices: {values!r}")
    return [str(value) for value in values]
