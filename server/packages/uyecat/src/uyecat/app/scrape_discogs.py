"""Collect one Discogs artist or label: listing, masters' editions, then the releases.

Three queues, each resumable on its own and each committed in small pieces, so a run that
stops anywhere (Ctrl-C, a request budget, a long Retry-After, a crash) loses at most the unit
in flight and **re-running the same command continues**:

1. the listing, page by page (``sync_state.next_page``);
2. masters the listing showed, whose editions come from ``/masters/{id}/versions``. A master
   is not an edition and its id is not a release id, so it is only ever a way to find
   releases. Its progress is shared by every target that lists it, so the editions another walk
   has read are then taken from the database (``releases_shared``);
3. listed releases not fetched yet (stubs), one per commit. One that fails is stepped over
   and left for the next run.

A finished run has nothing in any queue, so running it again costs no requests. ``--refresh``
reads the listing and the masters' versions again and fetches what is new; ``--force`` does that
and makes every listed release due for a refetch. Both are resumed by the task, or by a plain
re-run without the option.

A 404 on a listed release or master means it was deleted or merged. It is recorded as gone,
counted, and not asked for again; it does not fail the run. A 404 in the middle of a listing ends
that listing and the run ends ``partial``: what lay behind it is only found by reading it again.

Every run is a task in ``ops.tasks``, with its counters and links committed together with the
data they describe. ``discogs.sync_state`` is only the bookmark: where the next run goes on.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import structlog

from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.app.source_links import (
    discogs_links,
    discogs_target,
)
from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
    StopController,
    StopReason,
)
from uyecat.app.tasks import (
    REFRESHED,
    RESTARTED,
    TaskRun,
    describe_safely,
    guard_task,
    reopen,
    report_fetching,
    without_requests,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsFetched,
    DiscogsLabel,
    DiscogsRelease,
    DiscogsTarget,
    ListingPage,
    PendingMaster,
)
from uyecat.domain.discogs_ports import (
    DiscogsGateway,
    DiscogsRepository,
    DiscogsUnitOfWorkFactory,
)
from uyecat.domain.errors import (
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    ScrapeTask,
    TaskEntityRole,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyecat.domain.ports import (
    ProgressReporter,
)

log = structlog.get_logger(__name__)

MAIN_ROLE = "Main"
MASTER_BATCH = 20
RELEASES_FAILED = "releases_failed"
PAGES_MISSING = "listing_pages_missing"
TASK_KIND_OF_TARGET = {
    DiscogsTarget.artist: TaskKind.artist_catalog,
    DiscogsTarget.label: TaskKind.label,
}


@dataclass(frozen=True, slots=True)
class DiscogsRequest:
    target_type: DiscogsTarget
    target_id: int
    force: bool = False
    refresh: bool = False
    # An artist listing carries a role per item; by default only the artist's own work.
    all_roles: bool = False
    store_raw_payloads: bool = True
    per_page: int = 100


@dataclass(slots=True)
class DiscogsReport:
    """What a run did, as counters and ids. Carries no Discogs content.

    ``counters`` add up over the attempts at the task; ``attempt_counters`` and ``requests``
    are those of this run.
    """

    target_type: DiscogsTarget
    target_id: int
    status: TaskStatus
    counters: dict[str, int] = field(default_factory=dict)
    attempt_counters: dict[str, int] = field(default_factory=dict)
    task_id: UUID | None = None
    requests: int = 0
    stop_reason: StopReason | None = None
    error: str | None = None
    # Of a failed run: trying again later may help, as `ScraperError.transient` says.
    transient: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": str(self.task_id) if self.task_id else None,
            "target_type": self.target_type.value,
            "target_id": self.target_id,
            "status": self.status.value,
            "counters": dict(sorted(self.counters.items())),
            "attempt_counters": dict(sorted(self.attempt_counters.items())),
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
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        progress: ProgressReporter | None = None,
    ) -> None:
        self._gateway = gateway
        self._uow_factory = uow_factory
        self._stop = stop
        self._release_batch = max(1, release_batch)
        self._clock = clock
        self._progress = progress or NullProgressReporter()
        self._cut: StopReason | None = None

    async def execute(
        self, request: DiscogsRequest, *, existing_task: ScrapeTask | None = None
    ) -> DiscogsReport:
        task = existing_task or self._new_task(request)
        async with guard_task(self._uow_factory, task, self._clock, describe=describe_safely):
            if existing_task is not None:
                reopen(task)
            run = TaskRun(self._uow_factory, task, self._stop, self._clock)
            self._cut = None
            await run.start()
            error: str | None = None
            failed = transient = False
            try:
                await self._run(request, run)
            except QuotaExhaustedError as exc:
                # Not a failure: the allowance is spent, committed work is good.
                self._stop.request(StopReason.quota, resets_at=exc.resets_at)
                self._cut = StopReason.quota
                error = str(exc)
            except ScraperError as exc:
                log.exception("discogs scrape failed", error=str(exc))
                failed, transient = True, exc.transient
                error = str(exc)
            missed = run.counters[RELEASES_FAILED]
            if missed and error is None:
                error = f"releases not fetched: {missed}; the next run tries them again"
            missing = run.counters[PAGES_MISSING]
            if missing:
                # The listing is closed, so no later run would mention it: say it in any case.
                note = f"listing pages Discogs did not serve: {missing}; try --refresh to read them"
                error = f"{error}. {note}" if error else note
            if failed:
                status = TaskStatus.failed
            elif self._cut is not None or missed or missing:
                status = TaskStatus.partial
            else:
                status = TaskStatus.succeeded
            await run.close(status, error)
            return DiscogsReport(
                target_type=request.target_type,
                target_id=request.target_id,
                status=status,
                counters=without_requests(task.counters),
                attempt_counters=without_requests(task.attempt_counters),
                task_id=task.id,
                requests=run.requests,
                stop_reason=self._cut,
                error=error,
                transient=transient,
            )

    def _new_task(self, request: DiscogsRequest) -> ScrapeTask:
        return ScrapeTask(
            id=uuid4(),
            source=TaskSource.discogs,
            kind=TASK_KIND_OF_TARGET[request.target_type],
            status=TaskStatus.running,
            started_at=self._clock(),
            target=str(request.target_id),
            params={
                "force": request.force,
                "refresh": request.refresh,
                "all_roles": request.all_roles,
                "store_raw_payloads": request.store_raw_payloads,
            },
        )

    def _stopped(self) -> bool:
        """Whether to leave the work that remains; ask only where some does."""
        reason = self._stop.check()
        if reason is not None:
            self._cut = reason
        return reason is not None

    async def _run(self, request: DiscogsRequest, run: TaskRun) -> None:
        if self._stopped():
            return
        await self._ensure_entity(request, run)
        if request.force:
            async with self._uow_factory(run.task.id) as uow:
                await uow.discogs.reset_sync_state(request.target_type, request.target_id)
                run.counters[RESTARTED] += 1
                # A restart is a refresh too, so a resume must not re-open the listing for it.
                if request.refresh:
                    run.counters[REFRESHED] += 1
                await run.commit(uow)
        elif request.refresh:
            async with self._uow_factory(run.task.id) as uow:
                await uow.discogs.refresh_listing(request.target_type, request.target_id)
                run.counters[REFRESHED] += 1
                await run.commit(uow)
        if not await self._walk_listing(request, run):
            return
        if not await self._expand_masters(request, run):
            return
        await self._link_known_editions(request, run)
        await self._fetch_releases(request, run)

    async def _ensure_entity(self, request: DiscogsRequest, run: TaskRun) -> None:
        """Fetch the artist or label itself unless it is already stored in full."""
        target = discogs_target(request.target_type, request.target_id)
        async with self._uow_factory(run.task.id) as uow:
            stored = (
                await uow.discogs.get_artist(request.target_id)
                if request.target_type is DiscogsTarget.artist
                else await uow.discogs.get_label(request.target_id)
            )
            if stored is not None and not stored.is_stub and not request.force:
                await uow.provenance.link_entities(run.task.id, target)
                await run.commit(uow)
                return
        # Fetched outside a transaction: a request may wait minutes for the rate limit.
        fetched: DiscogsFetched[DiscogsArtist] | DiscogsFetched[DiscogsLabel]
        if request.target_type is DiscogsTarget.artist:
            fetched = await self._gateway.get_artist(request.target_id)
        else:
            fetched = await self._gateway.get_label(request.target_id)
        async with self._uow_factory(run.task.id) as uow:
            if isinstance(fetched.value, DiscogsArtist):
                await uow.discogs.upsert_artists([fetched.value])
            else:
                await uow.discogs.upsert_labels([fetched.value])
            await self._store_raw(uow.discogs, request, fetched)
            await uow.provenance.link_entities(run.task.id, target)
            run.counters["entity_fetched"] += 1
            await run.commit(uow)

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

    async def _walk_listing(self, request: DiscogsRequest, run: TaskRun) -> bool:
        """Record the listing page by page. False when the run was asked to stop."""
        async with self._uow_factory(run.task.id) as uow:
            state = await uow.discogs.get_sync_state(request.target_type, request.target_id)
        if state is not None and state.completed_at is not None:
            return True
        page = state.next_page if state else 1
        announced = state.total_pages if state else None
        while True:
            if self._stopped():
                return False
            listing = await self._listing_page(request, page)
            if listing is None:
                self._note_missing(run, page, announced)
                last = max(page - 1, 1)
                listing = ListingPage(page=last, total_pages=last)
            else:
                run.counters["listing_pages"] += 1
                announced = listing.total_pages
            releases = tuple(r for r in listing.releases if self._wanted(request, r.role))
            masters = tuple(m for m in listing.masters if self._wanted(request, m.role))
            run.counters["releases_listed"] += len(releases)
            run.counters["masters_listed"] += len(masters)
            run.counters["items_skipped_by_role"] += (
                len(listing.releases) + len(listing.masters) - len(releases) - len(masters)
            )
            async with self._uow_factory(run.task.id) as uow:
                await uow.discogs.record_listing_page(
                    request.target_type,
                    request.target_id,
                    releases,
                    page=listing.page,
                    total_pages=listing.total_pages,
                    masters=masters,
                )
                await run.commit(uow)
            if listing.page >= listing.total_pages:
                return True
            page = listing.page + 1

    @staticmethod
    def _note_missing(run: TaskRun, page: int, announced: int | None) -> None:
        """Count the pages lost to a 404 for *page*, out of as many as were *announced*.

        One page less at the end is a listing that shrank while it was being paged. The listing
        is closed either way: a page that is always refused must not hold up the queue.
        """
        missing = (announced or page) - page + 1
        if missing > 1 or page == 1:
            run.counters[PAGES_MISSING] += max(missing, 1)

    @staticmethod
    def _wanted(request: DiscogsRequest, role: str) -> bool:
        if request.target_type is not DiscogsTarget.artist or request.all_roles:
            return True
        return role.casefold() == MAIN_ROLE.casefold()

    async def _expand_masters(self, request: DiscogsRequest, run: TaskRun) -> bool:
        while True:
            async with self._uow_factory(run.task.id) as uow:
                pending = await uow.discogs.pending_masters(
                    request.target_type, request.target_id, limit=MASTER_BATCH
                )
            if not pending:
                return True
            for master in pending:
                if not await self._expand_master(request, master, run):
                    return False

    async def _expand_master(
        self, request: DiscogsRequest, master: PendingMaster, run: TaskRun
    ) -> bool:
        """List one master's editions page by page. False when the run was asked to stop."""
        page = master.next_page
        # Not stored, so a run that goes on from a later page cannot tell how many were due.
        announced: int | None = None
        while True:
            if self._stopped():
                return False
            listing = await self._gateway.master_versions_page(
                master.id, page, per_page=request.per_page
            )
            async with self._uow_factory(run.task.id) as uow:
                if listing is None and page == 1:
                    await uow.discogs.mark_gone(DiscogsEntityType.master, master.id)
                    run.counters["masters_gone"] += 1
                    await run.commit(uow)
                    return True
                if listing is None:
                    self._note_missing(run, page, announced)
                    listing = ListingPage(page=page - 1, total_pages=page - 1)
                else:
                    announced = listing.total_pages
                    run.counters["version_pages"] += 1
                    run.counters["releases_listed"] += len(listing.releases)
                done = listing.page >= listing.total_pages or not listing.releases
                run.counters["masters_expanded"] += done
                await uow.discogs.record_master_versions_page(
                    request.target_type,
                    request.target_id,
                    master.id,
                    listing,
                    role=master.role,
                )
                await run.commit(uow)
            if done:
                return True
            page = listing.page + 1

    async def _link_known_editions(self, request: DiscogsRequest, run: TaskRun) -> None:
        """List the editions of shared masters that the walks of other targets have read."""
        async with self._uow_factory(run.task.id) as uow:
            added = await uow.discogs.link_known_editions(request.target_type, request.target_id)
            if added:
                run.counters["releases_shared"] += len(added)
                await run.commit(uow)

    async def _fetch_releases(self, request: DiscogsRequest, run: TaskRun) -> None:
        """Fetch what is due, one release per transaction, stepping over the ones that fail.

        A failed release stays in the queue for the next run, behind nothing: ``after_id``
        keeps this run moving past it.
        """
        async with self._uow_factory(run.task.id) as uow:
            due = await uow.discogs.unfetched_release_ids(request.target_type, request.target_id)
        report_fetching(self._progress, run.task, len(due))
        after_id = 0
        failures = 0
        while True:
            async with self._uow_factory(run.task.id) as uow:
                ids = await uow.discogs.unfetched_release_ids(
                    request.target_type,
                    request.target_id,
                    after_id=after_id,
                    limit=self._release_batch,
                )
            if not ids:
                return
            for release_id in ids:
                if self._stopped():
                    return
                after_id = release_id
                try:
                    fetched = await self._gateway.get_release(release_id)
                except QuotaExhaustedError:
                    raise
                except ScraperError as exc:
                    log.warning("could not fetch release", release_id=release_id, error=str(exc))
                    await self._record_failure(run)
                    failures += 1
                    if failures == MAX_CONSECUTIVE_FAILURES:
                        raise
                    continue
                failures = 0
                await self._store_release(request, release_id, fetched, run)

    async def _record_failure(self, run: TaskRun) -> None:
        run.counters[RELEASES_FAILED] += 1
        async with self._uow_factory(run.task.id) as uow:
            await run.commit(uow)

    async def _store_release(
        self,
        request: DiscogsRequest,
        release_id: int,
        fetched: DiscogsFetched[DiscogsRelease] | None,
        run: TaskRun,
    ) -> None:
        if fetched is not None and fetched.value.id != release_id:
            # Never store one id's data under another, and never ask for it again.
            log.warning("discogs answered with another release", asked=release_id)
            fetched = None
        async with self._uow_factory(run.task.id) as uow:
            if fetched is None:
                await uow.discogs.mark_gone(DiscogsEntityType.release, release_id)
                run.counters["releases_gone"] += 1
            else:
                await uow.discogs.upsert_release(fetched.value)
                await self._store_raw(uow.discogs, request, fetched)
                run.counters["releases_fetched"] += 1
            # A member: it was listed, perhaps by an earlier task.
            links = discogs_links(
                DiscogsEntityType.release, [release_id], role=TaskEntityRole.member
            )
            await uow.provenance.link_entities(run.task.id, links)
            await run.commit(uow)
        self._progress.advance()
        if fetched is not None:
            self._stop.note_unit()
