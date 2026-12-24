"""In-memory doubles for the gateway and persistence ports."""

import math
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from copy import copy, deepcopy
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Self
from uuid import UUID

from tests.db.factories import make_raw_payload
from uyecat.app.task_scope import TaskScopedCatalogRepository
from uyecat.domain.errors import ScraperError
from uyecat.domain.models import (
    DEFAULT_CATALOG_PROFILE,
    Album,
    AlbumGroup,
    AlbumProfile,
    Artist,
    ArtistAlbumLink,
    ArtistCandidate,
    ArtistCredit,
    CatalogProfile,
    CatalogShape,
    CompletedAlbum,
    DataSource,
    DeepScope,
    EntityLink,
    EntityType,
    Fetched,
    LibraryStatus,
    Playlist,
    PlaylistTrack,
    RateLimit,
    RawCursor,
    RawPayload,
    ReleaseSummary,
    SavedItem,
    ScrapeTask,
    SearchPage,
    SourceId,
    TaskEntityLink,
    TaskEntityRole,
    TaskKind,
    TaskListFilter,
    TaskSource,
    Track,
)
from uyecat.domain.ports import (
    CatalogQueries,
    CatalogRepository,
    Kept,
    ProvenanceRepository,
    QuotaRepository,
    RawPayloadRepository,
    TaskRepository,
)
from uyecat.infra.spotify.errors import SpotifyAuthError
from uyecat.infra.spotify.pkce import PkceChallenge
from uyecat.infra.spotify.user_auth import UserToken, scope_flags

_PLACEHOLDER_ARTIST = Artist(source_id=SourceId(value="placeholder"), name="Placeholder")


def wrap[T](value: T, entity_type: EntityType, source_id: SourceId) -> Fetched[T]:
    return Fetched(
        value=value,
        raw=make_raw_payload(
            entity_type=entity_type,
            entity_source_id=source_id,
            endpoint=f"/{entity_type.value}s/{source_id.value}",
        ),
    )


@dataclass
class FakeCatalogRepository:
    artists: dict[str, Artist] = field(default_factory=dict)
    refs: dict[str, ArtistCredit] = field(default_factory=dict)
    albums: dict[str, Album] = field(default_factory=dict)
    links: dict[tuple[str, str], ArtistAlbumLink] = field(default_factory=dict)
    tracks: dict[str, Track] = field(default_factory=dict)
    playlists: dict[str, Playlist] = field(default_factory=dict)
    playlist_tracks: dict[str, list[PlaylistTrack]] = field(default_factory=dict)
    # Provider id -> the snapshot its stored items came from, as the real table records it.
    item_snapshots: dict[str, str] = field(default_factory=dict)
    items_fetched_at: dict[str, datetime] = field(default_factory=dict)
    artist_fetched_at: dict[str, datetime] = field(default_factory=dict)
    completions: dict[tuple[str, str], datetime] = field(default_factory=dict)
    album_completions: dict[tuple[str, str], datetime] = field(default_factory=dict)
    limits: dict[str, RateLimit] = field(default_factory=dict)
    raw: list[RawPayload] = field(default_factory=list)
    tasks: list[ScrapeTask] = field(default_factory=list)
    entity_links: dict[tuple[UUID, EntityType, int], TaskEntityLink] = field(default_factory=dict)
    # Stands in for the surrogate keys the real store mints.
    internal_ids: dict[tuple[EntityType, str], int] = field(default_factory=dict)
    # Which artists sit at position 0 of something, as `DeepScope.primary` selects on.
    primary_artists: set[str] = field(default_factory=set)

    def internal_id(self, entity_type: EntityType, source_id: SourceId) -> int:
        key = (entity_type, source_id.value)
        if key not in self.internal_ids:
            self.internal_ids[key] = len(self.internal_ids) + 1
        return self.internal_ids[key]

    def seed_artist(self, artist: Artist) -> Artist:
        """Store an artist the way an upsert would, assigning its internal id."""
        stored = replace(artist, id=self.internal_id(EntityType.artist, artist.source_id))
        self.artists[artist.source_id.value] = stored
        return stored

    def seed_album(self, album: Album) -> Album:
        stored = replace(album, id=self.internal_id(EntityType.album, album.source_id))
        self.albums[album.source_id.value] = stored
        return stored

    async def upsert_artists(self, artists: Sequence[Artist]) -> None:
        for artist in artists:
            internal = self.internal_id(EntityType.artist, artist.source_id)
            self.artists[artist.source_id.value] = replace(artist, id=internal)

    async def upsert_artist_credits(self, artist_credits: Sequence[ArtistCredit]) -> None:
        for credit in artist_credits:
            internal = self.internal_id(EntityType.artist, credit.source_id)
            self.refs.setdefault(credit.source_id.value, replace(credit, id=internal))

    async def upsert_albums(self, albums: Sequence[Album]) -> None:
        for album in albums:
            internal = self.internal_id(EntityType.album, album.source_id)
            self.albums[album.source_id.value] = replace(album, id=internal)

    async def upsert_album_stubs(self, albums: Sequence[Album]) -> None:
        """Mirror the real store: fill in blanks, never clear what a full fetch supplied."""
        for album in albums:
            internal = self.internal_id(EntityType.album, album.source_id)
            existing = self.albums.get(album.source_id.value)
            merged = replace(
                album,
                id=internal,
                label=album.label or (existing.label if existing else None),
                popularity=album.popularity or (existing.popularity if existing else None),
                external_ids=existing.external_ids if existing else album.external_ids,
                copyrights=existing.copyrights if existing else album.copyrights,
            )
            self.albums[album.source_id.value] = merged

    async def max_raw_payload_id(self) -> int:
        return len(self.raw)

    async def raw_payload_page(
        self, *, after: RawCursor | None, through_id: int, endpoint: str | None, limit: int
    ) -> list[RawPayload]:
        selected = [
            replace(item, row_id=index)
            for index, item in enumerate(self.raw, 1)
            if index <= through_id and (endpoint is None or item.endpoint == endpoint)
        ]
        selected.sort(key=lambda item: (item.fetched_at, item.row_id or 0))
        if after is not None:
            selected = [
                item
                for item in selected
                if (item.fetched_at, item.row_id or 0) > (after.fetched_at, after.row_id)
            ]
        return selected[:limit]

    async def upsert_artist_album_links(self, links: Sequence[ArtistAlbumLink]) -> None:
        self.links.update(
            {(link.artist_source_id.value, link.album_source_id.value): link for link in links}
        )

    async def upsert_tracks(self, tracks: Sequence[Track]) -> None:
        for track in tracks:
            internal = self.internal_id(EntityType.track, track.source_id)
            self.tracks[track.source_id.value] = replace(track, id=internal)

    async def upsert_playlists(self, playlists: Sequence[Playlist]) -> None:
        for playlist in playlists:
            internal = self.internal_id(EntityType.playlist, playlist.source_id)
            self.playlists[playlist.source_id.value] = replace(playlist, id=internal)

    async def replace_playlist_tracks(
        self,
        playlist: SourceId,
        entries: Sequence[PlaylistTrack],
    ) -> None:
        self.playlist_tracks[playlist.value] = list(entries)

    async def mark_playlist_items_fetched(
        self,
        playlist: SourceId,
        snapshot_id: str | None,
        fetched_at: datetime,
    ) -> None:
        if snapshot_id is not None:
            self.item_snapshots[playlist.value] = snapshot_id
        self.items_fetched_at[playlist.value] = fetched_at

    async def playlist_item_snapshots(self, *, since: datetime | None = None) -> dict[str, str]:
        return {
            playlist: snapshot
            for playlist, snapshot in self.item_snapshots.items()
            if since is None or self.items_fetched_at[playlist] >= since
        }

    async def upsert_raw_payloads(self, payloads: Sequence[RawPayload]) -> None:
        self.raw.extend(payloads)

    async def link_entities(
        self,
        task_id: UUID,
        entity_type: EntityType,
        links: Sequence[EntityLink],
    ) -> None:
        """Mirror the real table: append-only, and roles only ever get more specific."""
        now = datetime.now(UTC)
        for link in links:
            entity_id = self.internal_id(entity_type, link.source_id)
            key = (task_id, entity_type, entity_id)
            existing = self.entity_links.get(key)
            role = link.role
            if existing and (
                existing.role is TaskEntityRole.target or link.role is TaskEntityRole.discovered
            ):
                role = existing.role
            self.entity_links[key] = TaskEntityLink(
                task_id=task_id,
                entity_type=entity_type,
                entity_id=entity_id,
                role=role,
                added_at=link.added_at or (existing.added_at if existing else None),
                first_seen_at=existing.first_seen_at if existing else now,
                last_seen_at=now,
            )

    async def save_task(self, task: ScrapeTask) -> None:
        """Keep a copy: a later change to the caller's object is not stored until saved again."""
        self.tasks = [existing for existing in self.tasks if existing.id != task.id]
        self.tasks.append(deepcopy(task))

    async def recent_tasks(self, limit: int) -> list[ScrapeTask]:
        return deepcopy(list(reversed(self.tasks))[:limit])

    async def list_tasks(
        self, filters: TaskListFilter, *, limit: int, offset: int
    ) -> tuple[list[ScrapeTask], int]:
        tasks = list(reversed(self.tasks))
        if filters.sources:
            tasks = [task for task in tasks if task.source in filters.sources]
        if filters.statuses:
            tasks = [task for task in tasks if task.status in filters.statuses]
        if filters.kinds:
            tasks = [task for task in tasks if task.kind in filters.kinds]
        if filters.target:
            needle = filters.target.lower()
            tasks = [task for task in tasks if task.target and needle in task.target.lower()]
        if filters.since:
            tasks = [task for task in tasks if task.started_at >= filters.since]
        if filters.until:
            tasks = [task for task in tasks if task.started_at <= filters.until]
        return deepcopy(tasks[offset : offset + limit]), len(tasks)

    async def get_task(self, task_id: UUID) -> ScrapeTask | None:
        return deepcopy(next((task for task in self.tasks if task.id == task_id), None))

    async def child_tasks(self, task_id: UUID) -> list[ScrapeTask]:
        return deepcopy([task for task in self.tasks if task.parent_id == task_id])

    async def task_entity_counts(
        self, task_id: UUID, source: TaskSource = TaskSource.spotify
    ) -> dict[str, int]:
        if source is not TaskSource.spotify:
            return {}
        counts: dict[str, int] = {}
        for link in self.entity_links.values():
            if link.task_id == task_id:
                counts[link.entity_type.value] = counts.get(link.entity_type.value, 0) + 1
        return counts

    async def tasks_for_entity(
        self,
        entity_type: EntityType,
        source_id: SourceId,
    ) -> list[ScrapeTask]:
        entity_id = self.internal_ids.get((entity_type, source_id.value))
        ids = {
            link.task_id
            for link in self.entity_links.values()
            if link.entity_type is entity_type and link.entity_id == entity_id
        }
        return deepcopy([task for task in self.tasks if task.id in ids])

    async def get_artist(self, source_id: SourceId) -> Artist | None:
        return self.artists.get(source_id.value)

    async def find_artists_by_name(self, name: str, limit: int) -> list[Artist]:
        matches = [a for a in self.artists.values() if name.lower() in a.name.lower()]
        matches.sort(key=lambda a: a.name.lower() != name.lower())
        return matches[:limit]

    async def artist_album_links(
        self, artist_id: int, source: DataSource = DataSource.spotify
    ) -> list[ArtistAlbumLink]:
        return [
            link
            for link in self.links.values()
            if link.artist_source_id.source == source
            and self.internal_ids.get((EntityType.artist, link.artist_source_id.value)) == artist_id
        ]

    async def artist_releases(
        self, artist_id: int, source: DataSource = DataSource.spotify
    ) -> list[ReleaseSummary]:
        links = await self.artist_album_links(artist_id, source)
        by_album = {link.album_source_id.value: link for link in links}
        return [
            ReleaseSummary(
                album_id=album.id or 0,
                album_source_id=album.source_id.value,
                name=album.name,
                album_type=album.album_type,
                album_group=by_album[album.source_id.value].album_group,
                release_date=album.release_date,
                total_tracks=album.total_tracks,
                tracks_stored=sum(
                    1
                    for t in self.tracks.values()
                    if t.album_source_id.value == album.source_id.value
                ),
                source=source,
            )
            for album in self.albums.values()
            if album.source_id.value in by_album
        ]

    async def artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile = DEFAULT_CATALOG_PROFILE,
    ) -> list[SourceId]:
        chosen = {t.id for t in self.tasks if t.kind in set(sources) and t.parent_id is None}
        links = [
            link
            for link in self.entity_links.values()
            if link.entity_type is EntityType.artist and link.task_id in chosen
        ]
        enumerated = {
            link.entity_id
            for link in links
            if link.role in (TaskEntityRole.target, TaskEntityRole.member)
        }
        seen = {link.entity_id for link in links}
        return [
            source_id
            for value, source_id in self._known_artists().items()
            if self._chosen(value, scope, seen, enumerated)
            and self._is_stale(value, stale_before, profile)
        ]

    async def count_artists_to_deepen(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile = DEFAULT_CATALOG_PROFILE,
    ) -> int:
        return len(
            await self.artists_to_deepen(
                sources=sources, scope=scope, stale_before=stale_before, profile=profile
            )
        )

    async def max_artist_id(self) -> int:
        return max(self.internal_ids.values(), default=0)

    async def artists_to_deepen_page(
        self,
        *,
        sources: Sequence[TaskKind],
        scope: DeepScope,
        stale_before: datetime,
        profile: CatalogProfile,
        after_id: int,
        through_id: int,
        limit: int,
    ) -> list[ArtistCandidate]:
        artists = await self.artists_to_deepen(
            sources=sources, scope=scope, stale_before=stale_before, profile=profile
        )
        candidates = sorted(
            (
                ArtistCandidate(self.internal_id(EntityType.artist, artist), artist)
                for artist in artists
            ),
            key=lambda item: item.internal_id,
        )
        return [item for item in candidates if after_id < item.internal_id <= through_id][:limit]

    def _chosen(
        self,
        value: str,
        scope: DeepScope,
        seen: set[int],
        enumerated: set[int],
    ) -> bool:
        internal = self.internal_ids.get((EntityType.artist, value))
        if internal is None or internal not in seen:
            return False
        return scope is DeepScope.all or internal in enumerated or value in self.primary_artists

    def _known_artists(self) -> dict[str, SourceId]:
        """Every artist the store has heard of, placeholder credits included."""
        return {value: credit.source_id for value, credit in self.refs.items()} | {
            value: artist.source_id for value, artist in self.artists.items()
        }

    def _is_stale(self, value: str, stale_before: datetime, profile: CatalogProfile) -> bool:
        fetched = self.completions.get((value, profile.key))
        return fetched is None or fetched < stale_before

    async def mark_catalog_completed(
        self, artist: SourceId, profile: CatalogProfile, completed_at: datetime
    ) -> None:
        self.completions[(artist.value, profile.key)] = completed_at

    async def mark_albums_completed(
        self, albums: Sequence[SourceId], profile: AlbumProfile, completed_at: datetime
    ) -> None:
        for album in albums:
            self.album_completions[(album.value, profile.key)] = completed_at

    async def completed_albums(
        self, albums: Sequence[SourceId], profile: AlbumProfile, since: datetime
    ) -> list[CompletedAlbum]:
        return [
            CompletedAlbum(source_id=album, label=self.albums[album.value].label)
            for album in albums
            if any(
                (done := self.album_completions.get((album.value, key))) is not None
                and done >= since
                for key in profile.satisfied_by
            )
        ]

    async def link_stored_albums(self, task_id: UUID, albums: Sequence[SourceId]) -> None:
        wanted = {album.value for album in albums}
        tracks = [t for t in self.tracks.values() if t.album_source_id.value in wanted]
        artists = [c for value in wanted for c in self.albums[value].artists]
        artists += [credit for track in tracks for credit in track.artists]
        for entity_type, found in (
            (EntityType.album, albums),
            (EntityType.track, [track.source_id for track in tracks]),
            (EntityType.artist, [credit.source_id for credit in artists]),
        ):
            await self.link_entities(task_id, entity_type, [EntityLink(source_id=s) for s in found])

    async def record_rate_limit(self, limit: RateLimit) -> None:
        self.limits[limit.endpoint_group] = limit

    async def rate_limits(self) -> list[RateLimit]:
        return sorted(self.limits.values(), key=lambda limit: limit.endpoint_group)

    async def catalog_shape(
        self, include_groups: Sequence[AlbumGroup], *, page_size: int
    ) -> CatalogShape:
        artists = {artist_id for artist_id, _ in self.links}
        listed = Counter(
            (artist_id, link.album_group) for (artist_id, _), link in self.links.items()
        )
        chosen = [listed[(artist, group)] for artist in artists for group in set(include_groups)]
        return CatalogShape(
            walked_artists=len(artists),
            album_edges=sum(chosen),
            listing_requests=sum(max(1, math.ceil(albums / page_size)) for albums in chosen),
        )

    async def library_status(self) -> LibraryStatus:
        counts = await self.table_counts()
        return LibraryStatus(
            playlists=counts["playlists"],
            playlists_fresh=sum(
                self.item_snapshots.get(value) == playlist.snapshot_id is not None
                for value, playlist in self.playlists.items()
            ),
            playlist_tracks=sum(len(entries) for entries in self.playlist_tracks.values()),
            artists=counts["artists"],
            artists_fetched=len(self.artist_fetched_at),
            albums=counts["albums"],
            tracks=counts["tracks"],
        )

    async def table_counts(self) -> dict[str, int]:
        return {
            "artists": len(self.artists) + len(self.refs),
            "albums": len(self.albums),
            "tracks": len(self.tracks),
            "playlists": len(self.playlists),
            "raw_payloads": len(self.raw),
            "tasks": len(self.tasks),
            "task_entities": len(self.entity_links),
        }


def _fork(store: FakeCatalogRepository) -> FakeCatalogRepository:
    """Copy the containers, so that writes to one side do not show on the other.

    ``internal_ids`` stays shared: like a sequence, it is not rolled back.
    """
    forked = copy(store)
    for item in fields(store):
        if item.name != "internal_ids":
            setattr(forked, item.name, copy(getattr(store, item.name)))
    return forked


def _publish(
    before: FakeCatalogRepository,
    after: FakeCatalogRepository,
    target: FakeCatalogRepository,
) -> None:
    """Apply to *target* what changed between *before* and *after*, leaving the rest alone."""
    for item in fields(target):
        old, new = getattr(before, item.name), getattr(after, item.name)
        current = getattr(target, item.name)
        if item.name == "internal_ids":
            continue
        if item.name == "tasks":
            unchanged = {id(task) for task in old}
            changed = [task for task in new if id(task) not in unchanged]
            replaced = {task.id for task in changed}
            target.tasks = [task for task in target.tasks if task.id not in replaced] + changed
        elif isinstance(new, dict):
            for key in old.keys() - new.keys():
                current.pop(key, None)
            current.update({k: v for k, v in new.items() if k not in old or old[k] is not v})
        elif isinstance(new, list):
            current.extend(new[len(old) :])
        else:
            current.update(new - old)


class FakeUnitOfWork:
    """Mirrors the real unit of work: its own transaction, and the task-scoping decorator.

    Reads and writes go to a private copy of the store. Only ``commit`` carries the writes
    over; leaving the block without it, by an exception or otherwise, discards them.
    """

    # Declared as the port type so the double satisfies the invariant protocol attribute.
    catalog: CatalogRepository
    queries: CatalogQueries
    quotas: QuotaRepository
    payloads: RawPayloadRepository
    provenance: ProvenanceRepository
    tasks: TaskRepository

    def __init__(self, catalog: FakeCatalogRepository, *, task_id: UUID | None = None) -> None:
        self.store = catalog
        self._task_id = task_id
        self._begin()

    def _begin(self) -> None:
        working = _fork(self.store)
        self._working = working
        self._before = _fork(working)
        self.queries = working
        self.quotas = working
        self.payloads = working
        self.provenance = working
        self.tasks = working
        base: CatalogRepository = working
        self.catalog = (
            TaskScopedCatalogRepository(base, self._task_id, working)
            if self._task_id is not None
            else base
        )

    async def __aenter__(self) -> Self:
        self._begin()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._begin()

    async def commit(self) -> None:
        _publish(self._before, self._working, self.store)
        self._begin()

    async def rollback(self) -> None:
        self._begin()


@dataclass
class FakeGateway:
    """Serves prepared catalog data and records what was asked for."""

    artist: Artist = field(default_factory=lambda: _PLACEHOLDER_ARTIST)
    links: list[ArtistAlbumLink] = field(default_factory=list)
    albums: dict[str, Album] = field(default_factory=dict)
    album_tracks: dict[str, list[Track]] = field(default_factory=dict)
    full_tracks: dict[str, Track] = field(default_factory=dict)
    search_results: list[Artist] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    album_batches: list[list[str]] = field(default_factory=list)
    track_batches: list[list[str]] = field(default_factory=list)
    album_track_calls: list[str] = field(default_factory=list)
    artist_calls: int = 0
    # Pages of candidate ids a label search hands back, keyed by label.
    label_hits: dict[str, list[SearchPage]] = field(default_factory=dict)
    label_searches: list[tuple[str, tuple[int, int] | None]] = field(default_factory=list)
    fail_on_album: str | None = None
    # Raised instead of serving the entity, to stand in for an upstream refusal.
    artist_failure: Exception | None = None
    artist_failures: dict[str, Exception] = field(default_factory=dict)
    album_failure: Exception | None = None
    # By album id: reading the album, alone or in a batch, and listing its tracks.
    album_failures: dict[str, Exception] = field(default_factory=dict)
    album_track_failures: dict[str, Exception] = field(default_factory=dict)
    label_search_failure: Exception | None = None

    async def search_artists(self, query: str, limit: int) -> list[Artist]:
        self.searched.append(query)
        return self.search_results[:limit]

    async def get_artist(self, artist_id: str) -> Fetched[Artist]:
        self.artist_calls += 1
        if self.artist_failure is not None:
            raise self.artist_failure
        if artist_id in self.artist_failures:
            raise self.artist_failures[artist_id]
        asked_for = SourceId(value=artist_id)
        return wrap(replace(self.artist, source_id=asked_for), EntityType.artist, asked_for)

    async def iter_artist_albums(
        self, artist_id: str, include_groups: Sequence[AlbumGroup]
    ) -> AsyncIterator[ArtistAlbumLink]:
        for link in self.links:
            if link.artist_source_id.value == artist_id and link.album_group in include_groups:
                yield link

    async def get_albums(self, album_ids: Sequence[str]) -> list[Fetched[Album]]:
        self.album_batches.append(list(album_ids))
        if self.album_failure is not None:
            raise self.album_failure
        for album_id in album_ids:
            if album_id in self.album_failures:
                raise self.album_failures[album_id]
        if self.fail_on_album in album_ids:
            raise RuntimeError("upstream exploded")
        return [
            wrap(self.albums[i], EntityType.album, SourceId(value=i))
            for i in album_ids
            if i in self.albums
        ]

    async def iter_label_albums(
        self,
        label: str,
        *,
        years: tuple[int, int] | None = None,
    ) -> AsyncIterator[SearchPage]:
        self.label_searches.append((label, years))
        if self.label_search_failure is not None:
            raise self.label_search_failure
        for page in self.label_hits.get(label, []):
            yield page

    async def iter_album_tracks(self, album_id: str) -> AsyncIterator[Fetched[Track]]:
        self.album_track_calls.append(album_id)
        if album_id in self.album_track_failures:
            raise self.album_track_failures[album_id]
        for track in self.album_tracks.get(album_id, []):
            yield wrap(track, EntityType.track, track.source_id)

    async def get_tracks(self, track_ids: Sequence[str]) -> list[Fetched[Track]]:
        self.track_batches.append(list(track_ids))
        return [
            wrap(self.full_tracks[i], EntityType.track, SourceId(value=i))
            for i in track_ids
            if i in self.full_tracks
        ]


@dataclass
class FakeLibraryGateway:
    """Serves prepared library pages and records what was asked for."""

    user_id: str = "me"
    followed: list[Artist] = field(default_factory=list)
    saved_tracks: list[tuple[Track, datetime | None]] = field(default_factory=list)
    saved_albums: list[tuple[Album, datetime | None]] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    playlist_items: dict[str, list[PlaylistTrack]] = field(default_factory=dict)
    fetched_playlists: list[str] = field(default_factory=list)
    items_requested: list[str] = field(default_factory=list)
    playlist_listings: int = 0
    # Raised on the first item walk, to stand in for an upstream refusal mid-sweep.
    playlist_failure: Exception | None = None
    # Raised after a playlist's prepared items, so that the walk dies part way through.
    playlist_failures: dict[str, Exception] = field(default_factory=dict)

    async def current_user_id(self) -> str:
        return self.user_id

    async def iter_followed_artists(self) -> AsyncIterator[Fetched[Artist]]:
        for artist in self.followed:
            yield wrap(artist, EntityType.artist, artist.source_id)

    async def iter_saved_tracks(self) -> AsyncIterator[SavedItem[Track]]:
        for track, added_at in self.saved_tracks:
            yield SavedItem(
                value=track,
                raw=wrap(track, EntityType.track, track.source_id).raw,
                added_at=added_at,
            )

    async def iter_saved_albums(self) -> AsyncIterator[SavedItem[Album]]:
        for album, added_at in self.saved_albums:
            yield SavedItem(
                value=album,
                raw=wrap(album, EntityType.album, album.source_id).raw,
                added_at=added_at,
            )

    async def iter_my_playlists(self) -> AsyncIterator[Fetched[Playlist]]:
        self.playlist_listings += 1
        for playlist in self.playlists:
            yield wrap(playlist, EntityType.playlist, playlist.source_id)

    async def get_playlist(self, playlist_id: str) -> Fetched[Playlist]:
        self.fetched_playlists.append(playlist_id)
        found = next((p for p in self.playlists if p.source_id.value == playlist_id), None)
        if found is None:
            raise ScraperError(f"no playlist {playlist_id}")
        return wrap(found, EntityType.playlist, found.source_id)

    async def iter_playlist_items(self, playlist_id: str) -> AsyncIterator[PlaylistTrack]:
        self.items_requested.append(playlist_id)
        if self.playlist_failure is not None:
            raise self.playlist_failure
        for entry in self.playlist_items.get(playlist_id, []):
            yield entry
        if playlist_id in self.playlist_failures:
            raise self.playlist_failures[playlist_id]


@dataclass
class RecordingProgress:
    """Remembers what a use case told its progress reporter."""

    calls: list[tuple[str, int]] = field(default_factory=list)

    def set_total(self, total: int) -> None:
        self.calls.append(("total", total))

    def advance(self, step: int = 1) -> None:
        self.calls.append(("advance", step))


@dataclass
class FakeTokenStore:
    tokens: dict[str, UserToken] = field(default_factory=dict)

    async def load(self, client_id: str) -> UserToken | None:
        return self.tokens.get(client_id)

    async def save(self, token: UserToken) -> None:
        self.tokens[token.client_id] = token

    async def delete(self, client_id: str) -> None:
        self.tokens.pop(client_id, None)

    async def load_all(self) -> list[UserToken]:
        return list(self.tokens.values())


@dataclass
class FakeResetStash:
    """Moves logins aside and back, like the real one; ``decisions`` is only a count."""

    store: FakeTokenStore = field(default_factory=FakeTokenStore)
    decisions: int = 0
    calls: list[str] = field(default_factory=list)
    _held: dict[str, UserToken] = field(default_factory=dict)

    async def stash(self) -> None:
        self.calls.append("stash")
        self._held, self.store.tokens = self.store.tokens, {}

    async def restore(self) -> Kept:
        self.calls.append("restore")
        self.store.tokens |= self._held
        return Kept(logins=len(self._held), decisions=self.decisions)


class FakeUserTokens:
    """Stands in for the real provider."""

    def __init__(self, store: FakeTokenStore, client_id: str = "client") -> None:
        self._store = store
        self._client_id = client_id
        self.exchanged: list[str] = []

    async def token(self, *, refused: str | None = None) -> str:  # noqa: ARG002
        token = self._store.tokens.get(self._client_id)
        if token is None:
            raise SpotifyAuthError("not logged in")
        return token.access_token

    async def exchange_code(
        self,
        code: str,
        challenge: PkceChallenge,
        redirect_uri: str,  # noqa: ARG002
    ) -> UserToken:
        self.exchanged.append(code)
        token = UserToken(
            client_id=self._client_id,
            access_token="access",
            refresh_token="refresh",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            scopes=("user-library-read",),
            obtained_at=datetime.now(UTC),
        )
        assert challenge.verifier
        await self._store.save(token)
        return token


def require_login(store: FakeTokenStore, client_id: str, scopes: Sequence[str]) -> None:
    """Make the check the real context makes on opening, so CLI tests see the same error."""
    token = store.tokens.get(client_id)
    if token is None:
        raise SpotifyAuthError(f"not logged in; run `uyecat auth login {scope_flags(scopes)}`")
    missing = token.missing(scopes)
    if missing:
        raise SpotifyAuthError(
            f"missing scope(s) {', '.join(missing)}; run `uyecat auth login {scope_flags(missing)}`"
        )
