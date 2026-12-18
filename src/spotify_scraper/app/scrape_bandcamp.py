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
is written down in ``domain/bandcamp_ports.py``. Nothing here touches the Spotify ``tasks``
table: ``bandcamp.sync_state`` is the record.
"""

from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

import structlog

from spotify_scraper.app.stop import StopController, StopReason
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
    BandcampUnitOfWorkFactory,
)
from spotify_scraper.domain.errors import (
    BandcampError,
    BandcampNotFoundError,
    InvalidBandcampUrlError,
    QuotaExhaustedError,
    ScraperError,
)
from spotify_scraper.domain.models import TaskStatus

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
    """What a run did, as counters and ids. Carries no Bandcamp content."""

    kind: str
    url: str
    status: TaskStatus
    account_id: int | None = None
    item_type: BandcampItemType | None = None
    release_id: int | None = None
    counters: dict[str, int] = field(default_factory=dict)
    requests: int = 0
    stop_reason: StopReason | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "url": self.url,
            "status": self.status.value,
            "account_id": self.account_id,
            "item_type": self.item_type.value if self.item_type else None,
            "release_id": self.release_id,
            "counters": dict(sorted(self.counters.items())),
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
    ) -> None:
        self._fetcher = fetcher
        self._parser = parser
        self._uow_factory = uow_factory
        self._stop = stop
        self._release_batch = max(1, release_batch)

    async def execute_account(self, request: BandcampAccountRequest) -> BandcampReport:
        report = BandcampReport("account", request.url, TaskStatus.succeeded)
        counters: Counter[str] = Counter()
        await self._guarded(report, counters, lambda: self._run_account(request, report, counters))
        return report

    async def execute_release(self, request: BandcampReleaseRequest) -> BandcampReport:
        report = BandcampReport("release", request.url, TaskStatus.succeeded)
        counters: Counter[str] = Counter()
        await self._guarded(report, counters, lambda: self._run_release(request, report, counters))
        return report

    async def _guarded(
        self,
        report: BandcampReport,
        counters: Counter[str],
        run: Callable[[], Awaitable[None]],
    ) -> None:
        failed = False
        try:
            await run()
        except QuotaExhaustedError as exc:
            # Not a failure: the source asks to be left alone; committed work is good.
            self._stop.request(StopReason.quota)
            report.error = str(exc)
        except ScraperError as exc:
            log.exception("bandcamp run failed", error=str(exc))
            failed = True
            report.error = str(exc)
        reason = self._stop.check()
        if failed:
            report.status = TaskStatus.failed
        elif reason is not None:
            report.status = TaskStatus.partial
        report.counters = dict(counters)
        report.requests = self._stop.requests
        report.stop_reason = reason

    def _stopped(self) -> bool:
        return self._stop.check() is not None

    # -- one release ---------------------------------------------------------------------

    async def _run_release(
        self, request: BandcampReleaseRequest, report: BandcampReport, counters: Counter[str]
    ) -> None:
        host_of(request.url)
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
        async with self._uow_factory() as uow:
            await uow.bandcamp.upsert_release(release)
            if request.store_raw_payloads:
                await uow.bandcamp.upsert_raw_payloads(
                    [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
                )
            await uow.commit()
        counters["releases_fetched"] += 1
        self._stop.note_unit()

    # -- an account ----------------------------------------------------------------------

    async def _run_account(
        self, request: BandcampAccountRequest, report: BandcampReport, counters: Counter[str]
    ) -> None:
        host = host_of(request.url)
        if self._stopped():
            return
        account = await self._ensure_account(request, host, counters)
        report.account_id = account.id
        if request.force:
            async with self._uow_factory() as uow:
                await uow.bandcamp.reset_sync_state(account.id)
                await uow.commit()
        if not await self._walk_listing(request, account.id, counters):
            return
        await self._fetch_releases(request, account.id, counters)

    async def _ensure_account(
        self, request: BandcampAccountRequest, host: str, counters: Counter[str]
    ) -> BandcampAccount:
        """Fetch the account unless it is already stored in full."""
        async with self._uow_factory() as uow:
            stored = await uow.bandcamp.get_account_by_host(host)
            if stored is not None and not stored.is_stub and not request.force:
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
            await uow.commit()
            counters["account_fetched"] += 1
            return account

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
        self, request: BandcampAccountRequest, account_id: int, counters: Counter[str]
    ) -> bool:
        """Record the listing page by page. False when the run was asked to stop."""
        async with self._uow_factory() as uow:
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
                counters["listing_pages"] += 1
                counters["releases_listed"] += len(listing.releases)
                recorded_page = page
            # An empty page ends the listing whatever it claims, or it would never end.
            has_more = listing.has_more and bool(listing.releases)
            async with self._uow_factory() as uow:
                await uow.bandcamp.record_listing_page(
                    account_id,
                    listing.releases,
                    page=recorded_page,
                    total_pages=listing.total_pages,
                    has_more=has_more,
                )
                await uow.commit()
            if not has_more:
                return True
            page += 1

    async def _fetch_releases(
        self, request: BandcampAccountRequest, account_id: int, counters: Counter[str]
    ) -> None:
        while True:
            async with self._uow_factory() as uow:
                due = await uow.bandcamp.unfetched_releases(account_id, limit=self._release_batch)
                if not due:
                    return
                try:
                    for listed in due:
                        if self._stopped():
                            break
                        await self._fetch_release(uow.bandcamp, request, listed, counters)
                except ScraperError:
                    # Keep what this batch already holds; the error is handled by the caller.
                    await uow.commit()
                    raise
                await uow.commit()
            if self._stopped():
                return

    async def _fetch_release(
        self,
        repo: BandcampRepository,
        request: BandcampAccountRequest,
        listed: ListedRelease,
        counters: Counter[str],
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
            counters["releases_gone"] += 1
            return
        await repo.upsert_release(release)
        if request.store_raw_payloads:
            await repo.upsert_raw_payloads(
                [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
            )
        counters["releases_fetched"] += 1
        self._stop.note_unit()
