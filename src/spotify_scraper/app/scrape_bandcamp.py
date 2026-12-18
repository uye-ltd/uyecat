"""Collect one Bandcamp account, or one release, through the fetcher and parser ports.

An account run has three queues, each resumable on its own and each committed in small
pieces, so a run that stops anywhere (Ctrl-C, a request budget, a long Retry-After, a crash)
loses at most the unit in flight and **re-running the same command continues**:

1. the account itself, unless it is already stored in full;
2. its listing, page by page (``sync_state.next_page``);
3. listed releases not fetched yet (stubs), a few per commit.

A finished run has nothing in any queue, so running it again costs no requests. ``--force``
restarts the listing and makes every listed release due for a refetch, and that too is
resumable by a plain re-run.

A release the source no longer has (the fetcher says not found, or the parser returns
``None``) is recorded as gone, counted, and not asked for again; it does not fail the run.
Access being refused (``BandcampBlockedError``) ends the run at once with what was already
committed kept; it is never retried.

This module knows nothing about how Bandcamp is read. What it asks of the fetcher and parser
is written down in ``domain/bandcamp_ports.py``.

Every run is a task in ``ops.tasks``, with its counters and links committed together with the
data they describe; ``bandcamp.sync_state`` is only the bookmark. A run that cannot begin, for a
malformed URL or a fetcher that is not ready, leaves no task.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import structlog

from spotify_scraper.app.source_task_scope import bandcamp_account, bandcamp_release
from spotify_scraper.app.stop import StopController, StopReason
from spotify_scraper.app.tasks import (
    RESTARTED,
    TaskRun,
    describe_safely,
    guard_task,
    reopen,
    without_requests,
)
from spotify_scraper.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampDocumentKind,
    BandcampEntityType,
    BandcampItemType,
    BandcampListingPage,
    BandcampLocator,
    BandcampRawPayload,
    BandcampRelease,
    ListedRelease,
)
from spotify_scraper.domain.bandcamp_ports import (
    BandcampFetcher,
    BandcampParser,
    BandcampRepository,
    BandcampUnitOfWork,
    BandcampUnitOfWorkFactory,
)
from spotify_scraper.domain.errors import (
    BandcampError,
    BandcampNotFoundError,
    InvalidBandcampUrlError,
    QuotaExhaustedError,
    ScraperError,
)
from spotify_scraper.domain.models import (
    ScrapeTask,
    TaskEntityRole,
    TaskKind,
    TaskSource,
    TaskStatus,
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BandcampAccountRequest:
    url: str
    force: bool = False
    store_raw_payloads: bool = True


@dataclass(frozen=True, slots=True)
class BandcampReleaseRequest:
    url: str
    store_raw_payloads: bool = True


@dataclass(slots=True)
class BandcampReport:
    """What a run did, as counters and ids. Carries no Bandcamp content.

    ``counters`` add up over the attempts at the task; ``attempt_counters`` and ``requests``
    are those of this run. ``task_id`` is ``None`` when the run could not begin.
    """

    kind: str
    url: str
    status: TaskStatus
    account_id: int | None = None
    item_type: BandcampItemType | None = None
    release_id: int | None = None
    counters: dict[str, int] = field(default_factory=dict)
    attempt_counters: dict[str, int] = field(default_factory=dict)
    task_id: UUID | None = None
    requests: int = 0
    stop_reason: StopReason | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": str(self.task_id) if self.task_id else None,
            "kind": self.kind,
            "url": self.url,
            "status": self.status.value,
            "account_id": self.account_id,
            "item_type": self.item_type.value if self.item_type else None,
            "release_id": self.release_id,
            "counters": dict(sorted(self.counters.items())),
            "attempt_counters": dict(sorted(self.attempt_counters.items())),
            "requests": self.requests,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "error": self.error,
        }


def host_of(url: str) -> str:
    """Return the lower-cased host of an absolute http(s) URL; anything else is refused."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidBandcampUrlError(f"not an absolute http(s) URL with a host: {url!r}")
    return parts.hostname.lower()


def _entity_type(item_type: BandcampItemType) -> BandcampEntityType:
    return BandcampEntityType(item_type.value)


class ScrapeBandcampUseCase:
    def __init__(
        self,
        fetcher: BandcampFetcher,
        parser: BandcampParser,
        uow_factory: BandcampUnitOfWorkFactory,
        *,
        stop: StopController,
        release_batch: int = 10,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._fetcher = fetcher
        self._parser = parser
        self._uow_factory = uow_factory
        self._stop = stop
        self._release_batch = max(1, release_batch)
        self._clock = clock

    async def execute_account(
        self, request: BandcampAccountRequest, *, existing_task: ScrapeTask | None = None
    ) -> BandcampReport:
        params = {"force": request.force, "store_raw_payloads": request.store_raw_payloads}
        task = existing_task or self._new_task(TaskKind.account, request.url, params)
        report = BandcampReport("account", request.url, TaskStatus.succeeded)
        return await self._recorded(
            report,
            task,
            lambda run: self._run_account(request, report, run),
            resumed=existing_task is not None,
        )

    async def execute_release(
        self, request: BandcampReleaseRequest, *, existing_task: ScrapeTask | None = None
    ) -> BandcampReport:
        params = {"store_raw_payloads": request.store_raw_payloads}
        task = existing_task or self._new_task(TaskKind.release, request.url, params)
        report = BandcampReport("release", request.url, TaskStatus.succeeded)
        return await self._recorded(
            report,
            task,
            lambda run: self._run_release(request, report, run),
            resumed=existing_task is not None,
        )

    def _new_task(self, kind: TaskKind, url: str, params: dict[str, Any]) -> ScrapeTask:
        return ScrapeTask(
            id=uuid4(),
            source=TaskSource.bandcamp,
            kind=kind,
            status=TaskStatus.running,
            started_at=self._clock(),
            target=url,
            params=params,
        )

    async def _recorded(
        self,
        report: BandcampReport,
        task: ScrapeTask,
        work: Callable[[TaskRun], Awaitable[None]],
        *,
        resumed: bool,
    ) -> BandcampReport:
        try:
            host_of(report.url)
            self._fetcher.check_ready()
        except ScraperError as exc:
            # Nothing was begun, so there is nothing to record, nor a stored task to touch.
            log.exception("bandcamp run refused", error=str(exc))
            report.status = TaskStatus.failed
            report.error = str(exc)
            return report
        async with guard_task(self._uow_factory, task, self._clock, describe=describe_safely):
            if resumed:
                reopen(task)
            run = TaskRun(self._uow_factory, task, self._stop, self._clock)
            await run.start()
            report.status = await self._guarded(report, run, work)
            await run.close(report.status, report.error)
        report.task_id = task.id
        report.counters = without_requests(task.counters)
        report.attempt_counters = without_requests(task.attempt_counters)
        report.requests = run.requests
        return report

    async def _guarded(
        self, report: BandcampReport, run: TaskRun, work: Callable[[TaskRun], Awaitable[None]]
    ) -> TaskStatus:
        failed = False
        try:
            await work(run)
        except QuotaExhaustedError as exc:
            # Not a failure: the source asks to be left alone; committed work is good.
            self._stop.request(StopReason.quota)
            report.error = str(exc)
        except ScraperError as exc:
            log.exception("bandcamp run failed", error=str(exc))
            failed = True
            report.error = str(exc)
        report.stop_reason = self._stop.check()
        if failed:
            return TaskStatus.failed
        return TaskStatus.succeeded if report.stop_reason is None else TaskStatus.partial

    def _stopped(self) -> bool:
        return self._stop.check() is not None

    # -- one release ---------------------------------------------------------------------

    async def _run_release(
        self, request: BandcampReleaseRequest, report: BandcampReport, run: TaskRun
    ) -> None:
        if self._stopped():
            return
        locator = BandcampLocator(kind=BandcampDocumentKind.release, url=request.url)
        document = await self._fetcher.fetch(locator)
        release = self._parser.parse_release(document)
        if release is None:
            raise BandcampNotFoundError(f"no release found at {request.url}")
        report.account_id = release.account_id
        report.item_type = release.item_type
        report.release_id = release.id
        async with self._uow_factory(run.task.id) as uow:
            await uow.bandcamp.upsert_release(release)
            if request.store_raw_payloads:
                await uow.bandcamp.upsert_raw_payloads(
                    [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
                )
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(release.item_type, release.id, TaskEntityRole.target)],
            )
            run.counters["releases_fetched"] += 1
            await run.commit(uow)
        self._stop.note_unit()

    # -- an account ----------------------------------------------------------------------

    async def _run_account(
        self, request: BandcampAccountRequest, report: BandcampReport, run: TaskRun
    ) -> None:
        host = host_of(request.url)
        if self._stopped():
            return
        account = await self._ensure_account(request, host, run)
        report.account_id = account.id
        if request.force:
            async with self._uow_factory(run.task.id) as uow:
                await uow.bandcamp.reset_sync_state(account.id)
                run.counters[RESTARTED] += 1
                await run.commit(uow)
        if not await self._walk_listing(request, account.id, run):
            return
        await self._fetch_releases(request, account.id, run)

    async def _ensure_account(
        self, request: BandcampAccountRequest, host: str, run: TaskRun
    ) -> BandcampAccount:
        """Fetch the account unless it is already stored in full."""
        async with self._uow_factory(run.task.id) as uow:
            stored = await uow.bandcamp.get_account_by_host(host)
            if stored is not None and not stored.is_stub and not request.force:
                await self._link_target(uow, run, stored)
                await run.commit(uow)
                return stored
            locator = BandcampLocator(kind=BandcampDocumentKind.account, url=request.url)
            document = await self._fetcher.fetch(locator)
            parsed = self._parser.parse_account(document)
            if parsed is None:
                raise BandcampNotFoundError(f"no account found at {request.url}")
            account = replace(parsed, host=parsed.host or host)
            await uow.bandcamp.upsert_accounts([account])
            if request.store_raw_payloads:
                await uow.bandcamp.upsert_raw_payloads(
                    [BandcampRawPayload(BandcampEntityType.account, account.id, document)]
                )
            await self._link_target(uow, run, account)
            run.counters["account_fetched"] += 1
            await run.commit(uow)
            return account

    @staticmethod
    async def _link_target(uow: BandcampUnitOfWork, run: TaskRun, account: BandcampAccount) -> None:
        link = bandcamp_account(account.id, TaskEntityRole.target)
        await uow.provenance.link_entities(run.task.id, [link])

    async def _listing_page(
        self, request: BandcampAccountRequest, account_id: int, page: int
    ) -> BandcampListingPage | None:
        """One parsed listing page; ``None`` when a page past the first does not exist."""
        locator = BandcampLocator(
            kind=BandcampDocumentKind.listing, url=request.url, page=page, account_id=account_id
        )
        try:
            document = await self._fetcher.fetch(locator)
        except BandcampNotFoundError:
            if page == 1:
                raise
            return None
        return self._parser.parse_listing(document)

    async def _walk_listing(
        self, request: BandcampAccountRequest, account_id: int, run: TaskRun
    ) -> bool:
        """Record the listing page by page. False when the run was asked to stop."""
        async with self._uow_factory(run.task.id) as uow:
            state = await uow.bandcamp.get_sync_state(account_id)
        if state is not None and state.completed_at is not None:
            return True
        page = state.next_page if state else 1
        while True:
            if self._stopped():
                return False
            listing = await self._listing_page(request, account_id, page)
            if listing is None:
                # Past the end: the listing shrank while it was being paged.
                last = max(page - 1, 1)
                listing = BandcampListingPage(has_more=False, total_pages=last)
                recorded_page = last
            else:
                run.counters["listing_pages"] += 1
                run.counters["releases_listed"] += len(listing.releases)
                recorded_page = page
            # An empty page ends the listing whatever it claims, or it would never end.
            has_more = listing.has_more and bool(listing.releases)
            async with self._uow_factory(run.task.id) as uow:
                await uow.bandcamp.record_listing_page(
                    account_id,
                    listing.releases,
                    page=recorded_page,
                    total_pages=listing.total_pages,
                    has_more=has_more,
                )
                await run.commit(uow)
            if not has_more:
                return True
            page += 1

    async def _fetch_releases(
        self, request: BandcampAccountRequest, account_id: int, run: TaskRun
    ) -> None:
        while True:
            async with self._uow_factory(run.task.id) as uow:
                due = await uow.bandcamp.unfetched_releases(account_id, limit=self._release_batch)
                if not due:
                    return
                handled: list[ListedRelease] = []
                try:
                    for listed in due:
                        if self._stopped():
                            break
                        await self._fetch_release(uow.bandcamp, request, listed, run)
                        handled.append(listed)
                except ScraperError:
                    # Keep what this batch already holds; the error is handled by the caller.
                    await self._commit_releases(uow, run, handled)
                    raise
                await self._commit_releases(uow, run, handled)
            if self._stopped():
                return

    async def _commit_releases(
        self, uow: BandcampUnitOfWork, run: TaskRun, handled: Sequence[ListedRelease]
    ) -> None:
        """Link the batch as members: they were listed, perhaps by an earlier task."""
        links = [bandcamp_release(r.item_type, r.id, TaskEntityRole.member) for r in handled]
        await uow.provenance.link_entities(run.task.id, links)
        await run.commit(uow)

    async def _fetch_release(
        self,
        repo: BandcampRepository,
        request: BandcampAccountRequest,
        listed: ListedRelease,
        run: TaskRun,
    ) -> None:
        if not listed.url:
            raise BandcampError(
                f"{listed.item_type.value} {listed.id} was listed without a URL, so it cannot be "
                "fetched; the parser must give one for every listed release"
            )
        locator = BandcampLocator(
            kind=BandcampDocumentKind.release,
            url=listed.url,
            item_type=listed.item_type,
            item_id=listed.id,
        )
        document: BandcampDocument | None = None
        release: BandcampRelease | None = None
        try:
            document = await self._fetcher.fetch(locator)
        except BandcampNotFoundError:
            pass
        else:
            release = self._parser.parse_release(document)
        if release is not None and release.key != listed.key:
            # Never store one key's data under another, and never ask for it again.
            log.warning("bandcamp answered with another release", asked=listed.id)
            release = None
        if release is None or document is None:
            await repo.mark_gone(listed.item_type, listed.id)
            run.counters["releases_gone"] += 1
            return
        await repo.upsert_release(release)
        if request.store_raw_payloads:
            await repo.upsert_raw_payloads(
                [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
            )
        run.counters["releases_fetched"] += 1
        self._stop.note_unit()
