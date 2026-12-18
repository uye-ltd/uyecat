"""Collect one Discogs artist or label: listing, masters' editions, then the releases.

Three queues, each resumable on its own and each committed in small pieces, so a run that
stops anywhere (Ctrl-C, a request budget, a long Retry-After, a crash) loses at most the unit
in flight and **re-running the same command continues**:

1. the listing, page by page (``sync_state.next_page``);
2. masters the listing showed, whose editions come from ``/masters/{id}/versions``. A master
   is not an edition and its id is not a release id, so it is only ever a way to find
   releases;
3. listed releases not fetched yet (stubs), a few per commit.

A finished run has nothing in any queue, so running it again costs no requests. ``--force``
restarts the listing and makes every listed release due for a refetch, and that too is
resumable by a plain re-run.

A 404 on a listed release or master means it was deleted or merged. It is recorded as gone,
counted, and not asked for again; it does not fail the run.

Nothing here touches the Spotify ``tasks`` table: ``discogs.sync_state`` is the record.
"""

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import structlog

from spotify_scraper.app.stop import StopController, StopReason
from spotify_scraper.domain.discogs import (
    DiscogsEntityType,
    DiscogsFetched,
    DiscogsTarget,
    ListingPage,
    PendingMaster,
)
from spotify_scraper.domain.discogs_ports import (
    DiscogsGateway,
    DiscogsRepository,
    DiscogsUnitOfWorkFactory,
)
from spotify_scraper.domain.errors import QuotaExhaustedError, ScraperError
from spotify_scraper.domain.models import TaskStatus

log = structlog.get_logger(__name__)

MAIN_ROLE = "Main"
MASTER_BATCH = 20


@dataclass(frozen=True, slots=True)
class DiscogsRequest:
    target_type: DiscogsTarget
    target_id: int
    force: bool = False
    # An artist listing carries a role per item; by default only the artist's own work.
    all_roles: bool = False
    store_raw_payloads: bool = True
    per_page: int = 100


@dataclass(slots=True)
class DiscogsReport:
    """What a run did, as counters and ids. Carries no Discogs content."""

    target_type: DiscogsTarget
    target_id: int
    status: TaskStatus
    counters: dict[str, int] = field(default_factory=dict)
    requests: int = 0
    stop_reason: StopReason | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_type": self.target_type.value,
            "target_id": self.target_id,
            "status": self.status.value,
            "counters": dict(sorted(self.counters.items())),
            "requests": self.requests,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
        }


class ScrapeDiscogsUseCase:
    def __init__(
        self,
        gateway: DiscogsGateway,
        uow_factory: DiscogsUnitOfWorkFactory,
        *,
        stop: StopController,
        release_batch: int = 10,
    ) -> None:
        self._gateway = gateway
        self._uow_factory = uow_factory
        self._stop = stop
        self._release_batch = max(1, release_batch)

    async def execute(self, request: DiscogsRequest) -> DiscogsReport:
        counters: Counter[str] = Counter()
        error: str | None = None
        failed = False
        try:
            await self._run(request, counters)
        except QuotaExhaustedError as exc:
            # Not a failure: the allowance is spent, committed work is good.
            self._stop.request(StopReason.quota)
            error = str(exc)
        except ScraperError as exc:
            log.exception("discogs scrape failed", error=str(exc))
            failed = True
            error = str(exc)
        reason = self._stop.check()
        if failed:
            status = TaskStatus.failed
        elif reason is not None:
            status = TaskStatus.partial
        else:
            status = TaskStatus.succeeded
        return DiscogsReport(
            target_type=request.target_type,
            target_id=request.target_id,
            status=status,
            counters=dict(counters),
            requests=self._stop.requests,
            stop_reason=reason,
            error=error,
        )

    def _stopped(self) -> bool:
        return self._stop.check() is not None

    async def _run(self, request: DiscogsRequest, counters: Counter[str]) -> None:
        if self._stopped():
            return
        await self._ensure_entity(request, counters)
        if request.force:
            async with self._uow_factory() as uow:
                await uow.discogs.reset_sync_state(request.target_type, request.target_id)
                await uow.commit()
        if not await self._walk_listing(request, counters):
            return
        if not await self._expand_masters(request, counters):
            return
        await self._fetch_releases(request, counters)

    async def _ensure_entity(self, request: DiscogsRequest, counters: Counter[str]) -> None:
        """Fetch the artist or label itself unless it is already stored in full."""
        async with self._uow_factory() as uow:
            repo = uow.discogs
            stored = (
                await repo.get_artist(request.target_id)
                if request.target_type is DiscogsTarget.artist
                else await repo.get_label(request.target_id)
            )
            if stored is not None and not stored.is_stub and not request.force:
                return
            if request.target_type is DiscogsTarget.artist:
                artist = await self._gateway.get_artist(request.target_id)
                await repo.upsert_artists([artist.value])
                await self._store_raw(repo, request, artist)
            else:
                label = await self._gateway.get_label(request.target_id)
                await repo.upsert_labels([label.value])
                await self._store_raw(repo, request, label)
            await uow.commit()
            counters["entity_fetched"] += 1

    async def _store_raw(
        self, repo: DiscogsRepository, request: DiscogsRequest, fetched: DiscogsFetched[Any]
    ) -> None:
        if request.store_raw_payloads:
            await repo.upsert_raw_payloads([fetched.raw])

    async def _listing_page(self, request: DiscogsRequest, page: int) -> ListingPage | None:
        if request.target_type is DiscogsTarget.artist:
            return await self._gateway.artist_releases_page(
                request.target_id, page, per_page=request.per_page
            )
        return await self._gateway.label_releases_page(
            request.target_id, page, per_page=request.per_page
        )

    async def _walk_listing(self, request: DiscogsRequest, counters: Counter[str]) -> bool:
        """Record the listing page by page. False when the run was asked to stop."""
        async with self._uow_factory() as uow:
            state = await uow.discogs.get_sync_state(request.target_type, request.target_id)
        if state is not None and state.completed_at is not None:
            return True
        page = state.next_page if state else 1
        while True:
            if self._stopped():
                return False
            listing = await self._listing_page(request, page)
            if listing is None:
                # Past the end: the listing shrank while it was being paged.
                last = max(page - 1, 1)
                listing = ListingPage(page=last, total_pages=last)
            else:
                counters["listing_pages"] += 1
            releases = tuple(r for r in listing.releases if self._wanted(request, r.role))
            masters = tuple(m for m in listing.masters if self._wanted(request, m.role))
            counters["releases_listed"] += len(releases)
            counters["masters_listed"] += len(masters)
            counters["items_skipped_by_role"] += (
                len(listing.releases) + len(listing.masters) - len(releases) - len(masters)
            )
            async with self._uow_factory() as uow:
                await uow.discogs.record_listing_page(
                    request.target_type,
                    request.target_id,
                    releases,
                    page=listing.page,
                    total_pages=listing.total_pages,
                    masters=masters,
                )
                await uow.commit()
            if listing.page >= listing.total_pages:
                return True
            page = listing.page + 1

    @staticmethod
    def _wanted(request: DiscogsRequest, role: str) -> bool:
        if request.target_type is not DiscogsTarget.artist or request.all_roles:
            return True
        return role.casefold() == MAIN_ROLE.casefold()

    async def _expand_masters(self, request: DiscogsRequest, counters: Counter[str]) -> bool:
        while True:
            async with self._uow_factory() as uow:
                pending = await uow.discogs.pending_masters(
                    request.target_type, request.target_id, limit=MASTER_BATCH
                )
            if not pending:
                return True
            for master in pending:
                if not await self._expand_master(request, master, counters):
                    return False

    async def _expand_master(
        self, request: DiscogsRequest, master: PendingMaster, counters: Counter[str]
    ) -> bool:
        """List one master's editions page by page. False when the run was asked to stop."""
        page = master.next_page
        while True:
            if self._stopped():
                return False
            listing = await self._gateway.master_versions_page(
                master.id, page, per_page=request.per_page
            )
            async with self._uow_factory() as uow:
                if listing is None and page == 1:
                    await uow.discogs.mark_gone(DiscogsEntityType.master, master.id)
                    await uow.commit()
                    counters["masters_gone"] += 1
                    return True
                if listing is None:
                    listing = ListingPage(page=page - 1, total_pages=page - 1)
                else:
                    counters["version_pages"] += 1
                    counters["releases_listed"] += len(listing.releases)
                await uow.discogs.record_master_versions_page(
                    request.target_type,
                    request.target_id,
                    master.id,
                    listing,
                    role=master.role,
                )
                await uow.commit()
            if listing.page >= listing.total_pages or not listing.releases:
                counters["masters_expanded"] += 1
                return True
            page = listing.page + 1

    async def _fetch_releases(self, request: DiscogsRequest, counters: Counter[str]) -> None:
        while True:
            async with self._uow_factory() as uow:
                ids = await uow.discogs.unfetched_release_ids(
                    request.target_type, request.target_id, limit=self._release_batch
                )
                if not ids:
                    return
                try:
                    for release_id in ids:
                        if self._stopped():
                            break
                        await self._fetch_release(uow.discogs, request, release_id, counters)
                except ScraperError:
                    # Keep what this batch already holds; the error is handled by the caller.
                    await uow.commit()
                    raise
                await uow.commit()
            if self._stopped():
                return

    async def _fetch_release(
        self,
        repo: DiscogsRepository,
        request: DiscogsRequest,
        release_id: int,
        counters: Counter[str],
    ) -> None:
        fetched = await self._gateway.get_release(release_id)
        if fetched is not None and fetched.value.id != release_id:
            # Never store one id's data under another, and never ask for it again.
            log.warning("discogs answered with another release", asked=release_id)
            fetched = None
        if fetched is None:
            await repo.mark_gone(DiscogsEntityType.release, release_id)
            counters["releases_gone"] += 1
            return
        await repo.upsert_release(fetched.value)
        await self._store_raw(repo, request, fetched)
        counters["releases_fetched"] += 1
        self._stop.note_unit()
