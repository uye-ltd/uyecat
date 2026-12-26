"""Walks one source of the signed-in user's library into the catalog.

Playlists are incremental: one whose contents have not changed since they were last stored
costs nothing, so an interrupted run is resumed by running the same command again. Followed
artists, saved tracks and saved albums have no such marker and are read from the start; they
are cheap.
"""

from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

import structlog

from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.app.quota import (
    remember,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    commit_progress,
    finish,
    guard_task,
    reopen,
)
from uyecat.domain.errors import (
    NotAuthorizedError,
    PlaylistUnavailableError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.harvest import (
    Derived,
)
from uyecat.domain.models import (
    Album,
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
)
from uyecat.domain.ports import (
    CatalogGateway,
    LibraryGateway,
    ProgressReporter,
    UnitOfWork,
    UnitOfWorkFactory,
)

log = structlog.get_logger(__name__)

# The task param that says when the attempt which read the whole listing began.
LISTED_AT = "listed_at"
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

    @property
    def incremental(self) -> bool:
        """Whether a new run skips what an earlier one stored. The others start over."""
        return self in {LibrarySource.my_playlists, LibrarySource.playlist}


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
    attempt_counters: dict[str, int] = field(default_factory=dict)
    stop_reason: StopReason | None = None
    error: str | None = None
    # Of a failed run: trying again later may help, as `ScraperError.transient` says.
    transient: bool = False
    # `--force`: the same command would read everything again, only the task remembers its place.
    forced: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "task_id": str(self.task_id),
            "source": self.source.value,
            "status": self.status.value,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "counters": self.counters,
            "attempt_counters": self.attempt_counters,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
        }


@dataclass(slots=True)
class Harvest(Derived):
    """One batch from a source, written before the next one is read."""

    raw: list[RawPayload] = field(default_factory=list)
    # Links that deserve a role above `discovered`, tagged with the table they point at.
    members: list[tuple[EntityType, EntityLink]] = field(default_factory=list)
    playlist_contents: list[tuple[SourceId, list[PlaylistTrack]]] = field(default_factory=list)
    # Playlists whose stored items are already current, counted but not re-read.
    skipped_playlists: int = 0
    # Why this batch's playlist could not be read; its items are then left as they were.
    unread: str | None = None

    @property
    def progress(self) -> bool:
        """Whether storing this brings the sweep nearer to its end.

        A failed or unchanged playlist comes up in every run, so it must not use up a budget, or
        a repeated run would never get past it.
        """
        return self.unread is None and not self.skipped_playlists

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
        attempt_started = self._clock() if existing_task else task.started_at
        async with guard_task(self._uow_factory, task, self._clock, enabled=True):
            if existing_task is not None:
                reopen(task)
            counters: Counter[str] = Counter()
            unread: str | None = None
            progressed = False
            async with self._uow_factory(task.id) as uow:
                await uow.tasks.save_task(task)
                await uow.commit()

            try:
                # Batches are written as they arrive: a long sweep leaves finished work behind
                # instead of holding the whole library in memory until the end.
                resumed_from = existing_task.started_at if existing_task else None
                async for harvest in self._harvest(request, resumed_from):
                    await self._persist(task, request, harvest, counters)
                    unread = harvest.unread or unread
                    progressed = progressed or harvest.progress
                    if request.source in (LibrarySource.my_playlists, LibrarySource.playlist):
                        self._progress.advance(len(harvest.playlists))
                    else:
                        items = (
                            len(harvest.artists)
                            + len(harvest.albums)
                            + (len(harvest.tracks) if not harvest.albums else 0)
                        )
                        if items:
                            self._progress.advance(items)
                        self._stop.note_unit(items)
                    if self._stop.check_after(progressed=progressed):
                        break
            except QuotaExhaustedError as exc:
                # Not a failure: the allowance is spent and everything committed is good.
                self._stop.request(StopReason.quota, resets_at=exc.resets_at)
                log.warning("library scan stopped on quota", source=request.source.value)
                await remember(self._uow_factory, exc)
                return await self._finish(
                    task,
                    request,
                    counters,
                    TaskStatus.partial,
                    reason=self._stop.check(),
                    error=str(exc),
                )
            except ScraperError as exc:
                log.exception("library scan failed", source=request.source.value)
                report = await self._finish(
                    task,
                    request,
                    counters,
                    TaskStatus.failed,
                    reason=self._stop.check_after(progressed=progressed),
                    error=str(exc),
                )
                return replace(report, transient=exc.transient)

            error = None
            if unread is not None:
                failed = counters["playlists_failed"]
                error = f"{failed} playlist(s) could not be read; last: {unread}"
            reason = self._stop.check_after(progressed=progressed)
            status = TaskStatus.partial if error or reason else TaskStatus.succeeded
            # What is in the library now is told by the latest attempt that read a listing to its
            # end, whether or not every playlist on it could be read.
            if reason is None and request.source is not LibrarySource.playlist:
                task.params = {**task.params, LISTED_AT: attempt_started.isoformat()}
            return await self._finish(task, request, counters, status, reason=reason, error=error)

    # --- harvesting ---------------------------------------------------------

    async def _harvest(
        self, request: ScanRequest, resumed_from: datetime | None
    ) -> AsyncIterator[Harvest]:
        match request.source:
            case LibrarySource.followed_artists:
                harvests = self._harvest_followed()
            case LibrarySource.saved_tracks:
                harvests = self._harvest_saved_tracks()
            case LibrarySource.saved_albums:
                harvests = self._harvest_saved_albums(request)
            case LibrarySource.my_playlists:
                harvests = self._harvest_my_playlists(request, resumed_from)
            case LibrarySource.playlist:
                harvests = self._harvest_one_playlist(request)
        if self._stop.check():
            return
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
            harvest.add_track(item.value)
            harvest.raw.append(item.raw)
            harvest.note_member(EntityType.track, item.value.source_id, added_at=item.added_at)
            if len(harvest.tracks) >= BATCH_SIZE:
                yield harvest
                harvest = Harvest()
        yield harvest

    async def _harvest_saved_albums(self, request: ScanRequest) -> AsyncIterator[Harvest]:
        harvest = Harvest()
        async for item in self._library.iter_saved_albums():
            harvest.add_album(item.value)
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
        inline = {track.source_id.value for track in album.tracks}
        async for fetched in self._catalog.iter_album_tracks(album.source_id.value):
            if fetched.value.source_id.value in inline:
                continue
            harvest.add_track(fetched.value)
            harvest.raw.append(fetched.raw)

    async def _harvest_my_playlists(
        self, request: ScanRequest, resumed_from: datetime | None
    ) -> AsyncIterator[Harvest]:
        """Yield one batch per playlist: a natural boundary, and bounded in memory."""
        owner = await self._library.current_user_id() if request.owned_only else None
        stored = await self._stored_snapshots(request, resumed_from)
        failures = 0
        progressed = False
        async for item in self._library.iter_my_playlists():
            if self._stop.check_after(progressed=progressed):
                return
            playlist = item.value
            if owner is not None and playlist.owner_id != owner:
                continue
            harvest = Harvest()
            harvest.playlists.append(playlist)
            harvest.raw.append(item.raw)
            harvest.note_member(EntityType.playlist, playlist.source_id)
            failure: ScraperError | None = None
            if _is_current(playlist, stored):
                # Spotify's own advice: an unchanged snapshot means the stored items are
                # still right, so the whole item walk is skipped.
                harvest.skipped_playlists = 1
            else:
                failure = await self._try_playlist_tracks(harvest, playlist)
                if failure is None:
                    failures = 0
                elif not isinstance(failure, PlaylistUnavailableError):
                    # A refusal is about that playlist, and several may sit side by side; only
                    # other errors in a row mean that nothing works.
                    failures += 1
            yield harvest
            if failure is not None and failures == MAX_CONSECUTIVE_FAILURES:
                error = ScraperError(f"{failures} playlists in a row failed: {harvest.unread}")
                error.transient = failure.transient
                raise error
            if harvest.progress:
                progressed = True
                self._stop.note_unit()

    async def _try_playlist_tracks(
        self, harvest: Harvest, playlist: Playlist
    ) -> ScraperError | None:
        """Read the items, returning the error of a playlist that is to be stepped over."""
        try:
            await self._harvest_playlist_tracks(harvest, playlist)
        except QuotaExhaustedError, NotAuthorizedError:
            raise
        except ScraperError as exc:
            log.warning(
                "could not read playlist", playlist=playlist.source_id.value, error=str(exc)
            )
            harvest.unread = str(exc)
            return exc
        return None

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
        # Read to the end first: a listing that fails part way must leave nothing behind.
        walk = self._library.iter_playlist_items(playlist.source_id.value)
        entries = [entry async for entry in walk]
        for entry in entries:
            harvest.add_track(entry.track)
            harvest.raw.append(entry.raw)
            if members:
                harvest.note_member(
                    EntityType.track, entry.track.source_id, added_at=entry.added_at
                )
        harvest.playlist_contents.append((playlist.source_id, entries))

    async def _stored_snapshots(
        self, request: ScanRequest, resumed_from: datetime | None
    ) -> dict[str, str]:
        """Return what need not be read again: under `--force`, only what this task has read."""
        if request.force and resumed_from is None:
            return {}
        async with self._uow_factory() as uow:
            return await uow.queries.playlist_item_snapshots(
                since=resumed_from if request.force else None
            )

    # --- persistence --------------------------------------------------------

    async def _persist(
        self,
        task: ScrapeTask,
        request: ScanRequest,
        harvest: Harvest,
        counters: Counter[str],
    ) -> None:
        staged: Counter[str] = Counter(counters)
        staged["artists"] += len(harvest.artists)
        staged["albums"] += len(harvest.albums)
        staged["album_details"] += len(harvest.album_stubs)
        staged["tracks"] += len(harvest.tracks)
        staged["playlists"] += len(harvest.playlists)
        staged["playlists_skipped"] += harvest.skipped_playlists
        staged["members"] += len(harvest.members)
        if harvest.unread is not None:
            staged["playlists_failed"] += 1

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
                await uow.payloads.upsert_raw_payloads(harvest.raw)
            await commit_progress(uow, task, staged)
        counters.clear()
        counters.update(staged)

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
            await uow.provenance.link_entities(task.id, entity_type, links)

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
        reason: StopReason | None,
        error: str | None = None,
    ) -> ScanReport:
        finish(task, status, self._clock(), error)
        task.attempt_counters = dict(counters)
        async with self._uow_factory(task.id) as uow:
            await uow.tasks.save_task(task)
            await uow.commit()
        return ScanReport(
            task_id=task.id,
            source=request.source,
            status=status,
            started_at=task.started_at,
            finished_at=task.finished_at,
            counters=dict(task.counters),
            attempt_counters=dict(counters),
            stop_reason=reason,
            error=error,
            forced=request.force,
        )


def _is_current(playlist: Playlist, stored: dict[str, str]) -> bool:
    """Say whether the stored items came from the snapshot the provider now reports."""
    snapshot = playlist.snapshot_id
    return snapshot is not None and stored.get(playlist.source_id.value) == snapshot
