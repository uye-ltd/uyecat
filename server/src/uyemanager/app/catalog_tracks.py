"""Finding the recordings behind the source tracks and updating them in the catalog.

Tracks are read, matched and handed back one catalog artist at a time, so memory grows with the
largest artist and not with the number of tracks. Ids follow the same rules as in
``catalog_content``; only recordings that merged or split are looked at one by one.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import aclosing

import structlog

from uyemanager.app.catalog_content import (
    Numbered,
    assign_ids,
)
from uyemanager.domain.catalog import (
    SOURCE_PRIORITY,
    BuildState,
    CatalogKind,
    CatalogSource,
    ReleaseType,
    SourceKey,
    SourceSnapshot,
    TrackAssignment,
    TrackClaim,
    TrackRelease,
)
from uyemanager.domain.catalog_ports import (
    TrackStore,
)
from uyemanager.domain.track_matching import (
    TrackRecord,
    match_tracks,
)
from uyemanager.utils.timing import (
    log_duration,
)

log = structlog.get_logger(__name__)

# Discogs data must not be displayed, and tracks are for display.
TRACK_SOURCES = frozenset({CatalogSource.spotify, CatalogSource.bandcamp})
_BATCH = 20_000


def tracks_are_due(
    state: BuildState,
    previous: Mapping[CatalogKind, Mapping[SourceKey, int]],
    numbered: Mapping[CatalogKind, Numbered],
) -> bool:
    """Whether anything has changed that the tracks are made of, given the same rules.

    They come from the data of their sources, and from the ids ``track_releases`` and the artist of
    a track refer to. Discogs data and decisions reach them only by moving such an id.
    """
    if state.changed & TRACK_SOURCES:
        return True
    return any(
        _shown(previous[kind]) != _shown(numbered[kind].by_key)
        for kind in (CatalogKind.artist, CatalogKind.group, CatalogKind.release)
    )


def _shown(ids: Mapping[SourceKey, int]) -> dict[SourceKey, int]:
    return {key: catalog_id for key, catalog_id in ids.items() if key.source in TRACK_SOURCES}


async def update_tracks(
    store: TrackStore,
    snapshot: SourceSnapshot,
    numbered: Mapping[CatalogKind, Numbered],
    check_stop: Callable[[], None],
    *,
    reuse_search: bool,
) -> dict[str, int]:
    """Bring the tracks of the catalog up to date and return counters.

    *reuse_search* must be false when the way a text is indexed may have changed.
    *check_stop* is called between artists and raises when the build should end.
    """
    artist_ids = {
        key: artist_id
        for key, artist_id in numbered[CatalogKind.artist].by_key.items()
        if key.source in TRACK_SOURCES
    }
    with log_duration(log, "read tracks"):
        await store.prepare(artist_ids, track_releases(snapshot, numbered))
    check_stop()
    clusters = 0
    batch: list[TrackAssignment] = []
    with log_duration(log, "match tracks"):
        async with aclosing(store.by_artist()) as artists:
            async for tracks in artists:
                found = place(tracks, clusters)
                clusters = found[-1].cluster + 1
                batch += found
                if len(batch) >= _BATCH:
                    check_stop()
                    await store.assign(batch)
                    batch = []
        await store.assign(batch)
    log.info("catalog tracks matched", recordings=clusters)
    check_stop()
    with log_duration(log, "number tracks"):
        ids = settle(await store.contested_ids())
    counters = await store.write(ids, reuse_search=reuse_search)
    check_stop()
    return counters


def track_releases(
    snapshot: SourceSnapshot, numbered: Mapping[CatalogKind, Numbered]
) -> Iterable[TrackRelease]:
    """List the Spotify and Bandcamp releases of the catalog."""
    release_ids = numbered[CatalogKind.release].by_key
    group_ids = numbered[CatalogKind.group].by_key
    for key, edition in snapshot.editions.items():
        if key.source not in TRACK_SOURCES:
            continue
        label = snapshot.labels[edition.labels[0].label] if edition.labels else None
        yield TrackRelease(
            key=key,
            release_id=release_ids[key],
            group_id=group_ids[edition.work],
            type=ReleaseType.single if edition.type is ReleaseType.short else edition.type,
            year=edition.year,
            label=label.name if label else "",
            label_key=label.name_key if label else "",
        )


def place(tracks: Sequence[TrackRecord], first: int) -> list[TrackAssignment]:
    """Match the tracks of one artist; number the recordings from *first* on, without gaps."""
    clusters = match_tracks(tracks)
    numbers: dict[SourceKey, int] = {}
    placed: list[TrackAssignment] = []
    for track in tracks:
        number = numbers.setdefault(clusters.find(track.key), first + len(numbers))
        reason = clusters.reason(track.key)
        placed.append(
            TrackAssignment(number, track.key, reason.method if reason else None, track.isrc)
        )
    return sorted(placed)


def _rank(key: SourceKey) -> tuple[int, str]:
    return SOURCE_PRIORITY[key.source], key.key


def settle(claims: Iterable[TrackClaim]) -> dict[int, int]:
    """Decide which contested recording keeps which id. One that is left out needs a new id."""
    members: defaultdict[int, list[SourceKey]] = defaultdict(list)
    previous: dict[SourceKey, int] = {}
    for claim in claims:
        members[claim.cluster].append(claim.key)
        if claim.previous_id is not None:
            previous[claim.key] = claim.previous_id
    recording = {key: number for number, keys in members.items() for key in keys}
    ordered = sorted(members.values(), key=lambda keys: min(map(_rank, keys)))
    kept = assign_ids(ordered, previous)
    return {
        recording[keys[0]]: track_id
        for keys, track_id in zip(ordered, kept, strict=True)
        if track_id is not None
    }
