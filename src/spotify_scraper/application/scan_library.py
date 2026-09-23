"""Walks one source of the signed-in user's library into the catalog.

The sweep is incremental: a playlist whose contents have not changed since they were last
stored costs nothing, so an interrupted run is resumed by running the same command again.
"""

from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

import structlog

from spotify_scraper.application.progress import NullProgressReporter
from spotify_scraper.application.quota import remember
from spotify_scraper.application.stop import StopController, StopReason
from spotify_scraper.domain.errors import QuotaExhaustedError, ScraperError
from spotify_scraper.domain.models import (
    Album,
    Artist,
    ArtistCredit,
    EntityLink,
    EntityType,
    Playlist,
    PlaylistTrack,
    RawPayload,
    ScrapeTask,
    SourceId,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
    Track,
)
from spotify_scraper.domain.ports import (
    CatalogGateway,
    LibraryGateway,
    ProgressReporter,
    UnitOfWork,
    UnitOfWorkFactory,
)

log = structlog.get_logger(__name__)

# Items written per transaction, so a long sweep leaves finished work behind.
BATCH_SIZE = 200


class LibrarySource(StrEnum):
    """One command, one source. Sources are never mixed inside a task."""

    followed_artists = "followed_artists"
    saved_tracks = "saved_tracks"
    saved_albums = "saved_albums"
    my_playlists = "my_playlists"
    playlist = "playlist"

    @property
    def task_kind(self) -> TaskKind:
        return TaskKind(self.value)

    @property
    def scopes(self) -> tuple[str, ...]:
        """The least authorization this source needs."""
        return _SCOPES[self]


_SCOPES: dict[LibrarySource, tuple[str, ...]] = {
    LibrarySource.followed_artists: ("user-follow-read",),
    LibrarySource.saved_tracks: ("user-library-read",),
    LibrarySource.saved_albums: ("user-library-read",),
    LibrarySource.my_playlists: ("playlist-read-private", "playlist-read-collaborative"),
    LibrarySource.playlist: ("playlist-read-private",),
}

OWNED_ONLY_SCOPE = "user-read-private"


@dataclass(frozen=True, slots=True)
class ScanRequest:
    source: LibrarySource
    target: str | None = None
    owned_only: bool = False
    # Re-read playlists whose snapshot says they have not changed. Needed after a mapper
    # learns to keep something the stored rows were written without.
    force: bool = False
    market: str | None = None
    store_raw_payloads: bool = True
    fetch_album_tracks: bool = True


@dataclass(frozen=True, slots=True)
class ScanReport:
    task_id: UUID
    source: LibrarySource
    status: TaskStatus
    started_at: datetime
    finished_at: datetime | None = None
    counters: dict[str, int] = field(default_factory=dict)
    stop_reason: StopReason | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "task_id": str(self.task_id),
            "source": self.source.value,
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "counters": self.counters,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
        }


@dataclass(slots=True)
class Harvest:
    """One batch from a source, written before the next one is read."""

    artists: list[Artist] = field(default_factory=list)
    albums: list[Album] = field(default_factory=list)
    # Albums known only from the copy embedded in a track: written without clobbering
    # the fields a full fetch would have supplied.
    album_stubs: list[Album] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    credits: list[ArtistCredit] = field(default_factory=list)
    raw: list[RawPayload] = field(default_factory=list)
    # Links that deserve a role above `discovered`, tagged with the table they point at.
    members: list[tuple[EntityType, EntityLink]] = field(default_factory=list)
    playlist_contents: list[tuple[SourceId, list[PlaylistTrack]]] = field(default_factory=list)
    # Playlists whose stored items are already current, counted but not re-read.
    skipped_playlists: int = 0

    def note_member(
        self,
        entity_type: EntityType,
        source_id: SourceId,
        *,
        role: TaskEntityRole = TaskEntityRole.member,
        added_at: datetime | None = None,
    ) -> None:
        self.members.append(
            (entity_type, EntityLink(source_id=source_id, role=role, added_at=added_at))
        )

    def note_track(self, track: Track) -> None:
        self.tracks.append(track)
        self.credits.extend(track.artists)
        if track.album is not None:
            self.album_stubs.append(track.album)
            self.credits.extend(track.album.artists)

    def note_album(self, album: Album) -> None:
        self.albums.append(album)
        self.credits.extend(album.artists)
        # A full album payload already carries its first page of tracks; keeping them is
        # free, and their credits are what makes a later deep pass meaningful.
        for track in album.tracks:
            self.note_track(track)


class ScanLibraryUseCase:
    """Reads one library source and stores what it returns.

    Stopping is cooperative: the controller is consulted between playlists, never inside
    one, so a run that ends early leaves whole playlists behind rather than half of one.
    Walking each artist's full catalogue is a separate command — see ``deepen``.
    """

    def __init__(
        self,
        library: LibraryGateway,
        uow_factory: UnitOfWorkFactory,
        *,
        catalog: CatalogGateway | None = None,
        stop: StopController | None = None,
        progress: ProgressReporter | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._library = library
        self._uow_factory = uow_factory
        self._catalog = catalog
        self._stop = stop or StopController()
        self._progress = progress or NullProgressReporter()
        self._clock = clock

    async def execute(
        self, request: ScanRequest, *, existing_task: ScrapeTask | None = None
    ) -> ScanReport:
        task = existing_task or self._new_task(request)
        if existing_task is not None:
            _resume(task)
        counters: Counter[str] = Counter(task.counters)
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.save_task(task)
            await uow.commit()

        try:
            # Batches are written as they arrive: a long sweep leaves finished work behind
            # instead of holding the whole library in memory until the end.
            async for harvest in self._harvest(request):
                await self._persist(task, request, harvest, counters)
        except QuotaExhaustedError as exc:
            # Not a failure: the allowance is spent and everything committed is good.
            self._stop.request(StopReason.quota)
            log.warning("library scan stopped on quota", source=request.source.value)
            await remember(self._uow_factory, exc)
            return await self._finish(task, request, counters, TaskStatus.partial, error=str(exc))
        except ScraperError as exc:
            log.exception("library scan failed", source=request.source.value)
            return await self._finish(task, request, counters, TaskStatus.failed, error=str(exc))

        status = TaskStatus.partial if self._stop.check() else TaskStatus.succeeded
        return await self._finish(task, request, counters, status)

    # --- harvesting ---------------------------------------------------------

    async def _harvest(self, request: ScanRequest) -> AsyncIterator[Harvest]:
        match request.source:
            case LibrarySource.followed_artists:
                harvests = self._harvest_followed()
            case LibrarySource.saved_tracks:
                harvests = self._harvest_saved_tracks()
            case LibrarySource.saved_albums:
                harvests = self._harvest_saved_albums(request)
            case LibrarySource.my_playlists:
                harvests = self._harvest_my_playlists(request)
            case LibrarySource.playlist:
                harvests = self._harvest_one_playlist(request)
        async for harvest in harvests:
            yield harvest

    async def _harvest_followed(self) -> AsyncIterator[Harvest]:
        harvest = Harvest()
        async for item in self._library.iter_followed_artists():
            harvest.artists.append(item.value)
            harvest.raw.append(item.raw)
            harvest.note_member(EntityType.artist, item.value.source_id)
            if len(harvest.artists) >= BATCH_SIZE:
                yield harvest
                harvest = Harvest()
        yield harvest

    async def _harvest_saved_tracks(self) -> AsyncIterator[Harvest]:
        harvest = Harvest()
        async for item in self._library.iter_saved_tracks():
            harvest.note_track(item.value)
            harvest.raw.append(item.raw)
            harvest.note_member(EntityType.track, item.value.source_id, added_at=item.added_at)
            if len(harvest.tracks) >= BATCH_SIZE:
                yield harvest
                harvest = Harvest()
        yield harvest

    async def _harvest_saved_albums(self, request: ScanRequest) -> AsyncIterator[Harvest]:
        harvest = Harvest()
        async for item in self._library.iter_saved_albums():
            harvest.note_album(item.value)
            harvest.raw.append(item.raw)
            harvest.note_member(EntityType.album, item.value.source_id, added_at=item.added_at)
            await self._harvest_album_tail(harvest, item.value, request)
            if len(harvest.albums) >= BATCH_SIZE:
                yield harvest
                harvest = Harvest()
        yield harvest

    async def _harvest_album_tail(
        self,
        harvest: Harvest,
        album: Album,
        request: ScanRequest,
    ) -> None:
        """Page in the tracks beyond the single page the album payload carried."""
        total = album.tracks_total
        if not request.fetch_album_tracks or self._catalog is None or total is None:
            return
        if len(album.tracks) >= total:
            return
        async for fetched in self._catalog.iter_album_tracks(album.source_id.value):
            harvest.note_track(fetched.value)
            harvest.raw.append(fetched.raw)

    async def _harvest_my_playlists(self, request: ScanRequest) -> AsyncIterator[Harvest]:
        """Yield one batch per playlist: a natural boundary, and bounded in memory."""
        owner = await self._library.current_user_id() if request.owned_only else None
        stored: dict[str, str] = {} if request.force else await self._stored_snapshots()
        async for item in self._library.iter_my_playlists():
            if self._stop.check():
                return
            playlist = item.value
            if owner is not None and playlist.owner_id != owner:
                continue
            harvest = Harvest()
            harvest.playlists.append(playlist)
            harvest.raw.append(item.raw)
            harvest.note_member(EntityType.playlist, playlist.source_id)
            if _is_current(playlist, stored):
                # Spotify's own advice: an unchanged snapshot means the stored items are
                # still right, so the whole item walk is skipped.
                harvest.skipped_playlists = 1
            else:
                await self._harvest_playlist_tracks(harvest, playlist)
            yield harvest
            self._stop.note_unit()

    async def _harvest_one_playlist(self, request: ScanRequest) -> AsyncIterator[Harvest]:
        if not request.target:
            raise ScraperError("no playlist reference supplied")
        item = await self._library.get_playlist(request.target)
        harvest = Harvest()
        harvest.playlists.append(item.value)
        harvest.raw.append(item.raw)
        harvest.note_member(EntityType.playlist, item.value.source_id, role=TaskEntityRole.target)
        # The playlist is what was asked for, so its tracks are the collection members.
        await self._harvest_playlist_tracks(harvest, item.value, members=True)
        yield harvest

    async def _harvest_playlist_tracks(
        self,
        harvest: Harvest,
        playlist: Playlist,
        *,
        members: bool = False,
    ) -> None:
        entries: list[PlaylistTrack] = []
        async for entry in self._library.iter_playlist_items(playlist.source_id.value):
            entries.append(entry)
            harvest.note_track(entry.track)
            harvest.raw.append(entry.raw)
            if members:
                harvest.note_member(
                    EntityType.track, entry.track.source_id, added_at=entry.added_at
                )
        harvest.playlist_contents.append((playlist.source_id, entries))

    async def _stored_snapshots(self) -> dict[str, str]:
        async with self._uow_factory() as uow:
            return await uow.catalog.playlist_item_snapshots()

    # --- persistence --------------------------------------------------------

    async def _persist(
        self,
        task: ScrapeTask,
        request: ScanRequest,
        harvest: Harvest,
        counters: Counter[str],
    ) -> None:
        now = self._clock()
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.upsert_artist_credits(harvest.credits)
            await uow.catalog.upsert_artists(harvest.artists)
            await uow.catalog.upsert_albums(harvest.albums)
            await uow.catalog.upsert_album_stubs(harvest.album_stubs)
            await uow.catalog.upsert_tracks(harvest.tracks)
            await uow.catalog.upsert_playlists(harvest.playlists)
            await self._persist_playlist_contents(uow, harvest, now)
            await self._promote_members(task, uow, harvest)
            if request.store_raw_payloads:
                await uow.catalog.upsert_raw_payloads(harvest.raw)
            await uow.commit()

        counters["artists"] += len(harvest.artists)
        counters["albums"] += len(harvest.albums)
        counters["album_details"] += len(harvest.album_stubs)
        counters["tracks"] += len(harvest.tracks)
        counters["playlists"] += len(harvest.playlists)
        counters["playlists_skipped"] += harvest.skipped_playlists
        counters["members"] += len(harvest.members)

    async def _persist_playlist_contents(
        self,
        uow: UnitOfWork,
        harvest: Harvest,
        now: datetime,
    ) -> None:
        """Write a playlist's items, then vouch for the snapshot they came from."""
        snapshots = {p.source_id.value: p.snapshot_id for p in harvest.playlists}
        for playlist, entries in harvest.playlist_contents:
            await uow.catalog.replace_playlist_tracks(playlist, entries)
            await uow.catalog.mark_playlist_items_fetched(
                playlist, snapshots.get(playlist.value), now
            )

    async def _promote_members(self, task: ScrapeTask, uow: UnitOfWork, harvest: Harvest) -> None:
        """Raise collection members above the links made transitively."""
        by_type: dict[EntityType, list[EntityLink]] = {}
        for entity_type, link in harvest.members:
            by_type.setdefault(entity_type, []).append(link)
        for entity_type, links in by_type.items():
            await uow.catalog.link_entities(task.id, entity_type, links)

    # --- task bookkeeping ---------------------------------------------------

    def _new_task(self, request: ScanRequest) -> ScrapeTask:
        return ScrapeTask(
            id=uuid4(),
            kind=request.source.task_kind,
            status=TaskStatus.running,
            started_at=self._clock(),
            target=request.target,
            params={
                "source": request.source.value,
                "market": request.market,
                "owned_only": request.owned_only,
                "force": request.force,
                "store_raw_payloads": request.store_raw_payloads,
                "fetch_album_tracks": request.fetch_album_tracks,
            },
        )

    async def _finish(
        self,
        task: ScrapeTask,
        request: ScanRequest,
        counters: Counter[str],
        status: TaskStatus,
        *,
        error: str | None = None,
    ) -> ScanReport:
        reason = self._stop.check()
        task.status = status
        task.error = error
        task.counters = dict(counters)
        task.finished_at = self._clock()
        async with self._uow_factory(task.id) as uow:
            await uow.catalog.save_task(task)
            await uow.commit()
        return ScanReport(
            task_id=task.id,
            source=request.source,
            status=status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            counters=dict(counters),
            stop_reason=reason,
            error=error,
        )


def _resume(task: ScrapeTask) -> None:
    task.status = TaskStatus.running
    task.finished_at = None
    task.error = None


def _is_current(playlist: Playlist, stored: dict[str, str]) -> bool:
    """Say whether the stored items came from the snapshot the provider now reports."""
    snapshot = playlist.snapshot_id
    return snapshot is not None and stored.get(playlist.source_id.value) == snapshot
