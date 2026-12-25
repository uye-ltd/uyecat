"""Collect one Bandcamp account, or one release, through the fetcher and parser ports.

An account run has three queues, each resumable on its own and each committed in small
pieces, so a run that stops anywhere (Ctrl-C, a request budget, a long Retry-After, a crash)
loses at most the unit in flight and **re-running the same command continues**:

1. the account itself, unless it is already stored in full;
2. its listing, page by page (``sync_state.next_page``);
3. listed releases not fetched yet (stubs), one per commit.

Releases are fetched outside any transaction and committed one at a time. One that fails is
counted and stepped over, so it cannot block the queue; it stays due for the next run.
``MAX_CONSECUTIVE_FAILURES`` in a row end the run.

A search is asked about stopping between its pages, and an unfinished one saves nothing with
the task, so a resume searches again.

A request budget only takes effect after a run has stored something, because a budget spent on
searches alone would be spent the same way by every re-run.

A finished account run has nothing in any queue, so running it again costs no requests.
``--force`` restarts the listing and makes every listed release due for a refetch, and that
too is resumable by a plain re-run.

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

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID, uuid4

import structlog

from uyecat.app.bandcamp_search import (
    ARTIST_RELEASES_PARAM,
    artist_match,
    external_hit,
    pick_account,
    search_hit_dict,
    search_hit_from_dict,
)
from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.app.source_links import (
    bandcamp_account,
    bandcamp_release,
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
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampDocument,
    BandcampDocumentKind,
    BandcampEntityType,
    BandcampItemType,
    BandcampListingPage,
    BandcampLocator,
    BandcampRawPayload,
    BandcampRelease,
    BandcampSearchHit,
    ListedRelease,
    host_of,
)
from uyecat.domain.bandcamp_ports import (
    BandcampFetcher,
    BandcampParser,
    BandcampUnitOfWork,
    BandcampUnitOfWorkFactory,
)
from uyecat.domain.errors import (
    BandcampBlockedError,
    BandcampError,
    BandcampNotFoundError,
    BandcampRedirectError,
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

# Bandcamp serves no more hits than this for one query; a search that reaches it may have left
# some out, so the run says so.
SEARCH_RESULT_CAPS: Final[Mapping[BandcampEntityType, int]] = {
    BandcampEntityType.account: 100,
    BandcampEntityType.album: 100,
    BandcampEntityType.track: 500,
}
SEARCHES_CAPPED = "searches_capped"
RELEASES_FAILED = "releases_failed"


@dataclass(frozen=True, slots=True)
class BandcampAccountRequest:
    url: str
    force: bool = False
    refresh: bool = False
    store_raw_payloads: bool = True


@dataclass(frozen=True, slots=True)
class BandcampReleaseRequest:
    url: str
    store_raw_payloads: bool = True


@dataclass(frozen=True, slots=True)
class BandcampArtistRequest:
    """Collect every release of an artist found by name."""

    name: str
    force: bool = False
    refresh: bool = False
    store_raw_payloads: bool = True
    exact: bool = False
    account_url: str | None = None
    account_id: int | None = None
    strict: bool = False
    with_features: bool = False


@dataclass(frozen=True, slots=True)
class BandcampLabelRequest:
    """Collect every release of a label account found by name."""

    name: str
    force: bool = False
    refresh: bool = False
    store_raw_payloads: bool = True
    exact: bool = False
    account_url: str | None = None
    account_id: int | None = None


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
    # Of a failed run: trying again later may help, as `ScraperError.transient` says.
    transient: bool = False
    # True when any search for this task hit Bandcamp's per-filter result cap.
    search_capped: bool = False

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
            "search_capped": self.search_capped,
        }


def _entity_type(item_type: BandcampItemType) -> BandcampEntityType:
    return BandcampEntityType(item_type.value)


def _served_by(hit: BandcampSearchHit, host: str) -> bool:
    """Whether a hit that names no seller is on *host*, which makes it that account's own."""
    if not host or hit.account_id is not None or not hit.url:
        return False
    try:
        return host_of(hit.url) == host
    except ScraperError:
        return False


async def _write_release(
    uow: BandcampUnitOfWork,
    release: BandcampRelease,
    document: BandcampDocument,
    *,
    raw: bool,
) -> None:
    """Store a fetched release and, with *raw*, the document it was read from."""
    await uow.bandcamp.upsert_release(release)
    if raw:
        await uow.bandcamp.upsert_raw_payloads(
            [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
        )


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
        progress: ProgressReporter | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._parser = parser
        self._uow_factory = uow_factory
        self._stop = stop
        self._release_batch = max(1, release_batch)
        self._clock = clock
        self._progress = progress or NullProgressReporter()
        self._progress_total = 0
        self._failures = 0
        self._progressed = False
        self._cut: StopReason | None = None

    async def execute_account(
        self, request: BandcampAccountRequest, *, existing_task: ScrapeTask | None = None
    ) -> BandcampReport:
        params = {
            "force": request.force,
            "refresh": request.refresh,
            "store_raw_payloads": request.store_raw_payloads,
        }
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

    async def execute_artist(
        self, request: BandcampArtistRequest, *, existing_task: ScrapeTask | None = None
    ) -> BandcampReport:
        if request.strict and request.with_features:
            raise BandcampError("--strict and --with-features are mutually exclusive")
        params = {
            "force": request.force,
            "refresh": request.refresh,
            "store_raw_payloads": request.store_raw_payloads,
            "exact": request.exact,
            "account_url": request.account_url,
            "account_id": request.account_id,
            "strict": request.strict,
            "with_features": request.with_features,
        }
        task = existing_task or self._new_task(TaskKind.artist, request.name, params)
        report = BandcampReport("artist", request.name, TaskStatus.succeeded)
        return await self._recorded(
            report,
            task,
            lambda run: self._run_artist(request, report, run),
            resumed=existing_task is not None,
            validate_url=False,
            account_url=request.account_url,
        )

    async def execute_label(
        self, request: BandcampLabelRequest, *, existing_task: ScrapeTask | None = None
    ) -> BandcampReport:
        params = {
            "force": request.force,
            "refresh": request.refresh,
            "store_raw_payloads": request.store_raw_payloads,
            "exact": request.exact,
            "account_url": request.account_url,
            "account_id": request.account_id,
        }
        task = existing_task or self._new_task(TaskKind.label, request.name, params)
        report = BandcampReport("label", request.name, TaskStatus.succeeded)
        return await self._recorded(
            report,
            task,
            lambda run: self._run_label(request, report, run),
            resumed=existing_task is not None,
            validate_url=False,
            account_url=request.account_url,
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
        validate_url: bool = True,
        account_url: str | None = None,
    ) -> BandcampReport:
        try:
            if validate_url:
                host_of(report.url)
            elif not report.url.strip():
                raise BandcampError("Bandcamp search needs a non-empty name")
            if account_url is not None:
                host_of(account_url)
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
            self._failures = 0
            self._progressed = False
            self._cut = None
            await run.start()
            report.status = await self._guarded(report, run, work)
            await run.close(report.status, report.error)
        report.task_id = task.id
        report.counters = without_requests(task.counters)
        report.attempt_counters = without_requests(task.attempt_counters)
        report.requests = run.requests
        report.search_capped = bool(report.counters.get(SEARCHES_CAPPED))
        return report

    async def _guarded(
        self, report: BandcampReport, run: TaskRun, work: Callable[[TaskRun], Awaitable[None]]
    ) -> TaskStatus:
        failed = False
        try:
            await work(run)
        except QuotaExhaustedError as exc:
            # Not a failure: the source asks to be left alone; committed work is good.
            self._stop.request(StopReason.quota, resets_at=exc.resets_at)
            self._cut = StopReason.quota
            report.error = str(exc)
        except ScraperError as exc:
            log.exception("bandcamp run failed", error=str(exc))
            failed = True
            report.error, report.transient = str(exc), exc.transient
        report.stop_reason = self._cut
        missed = run.counters[RELEASES_FAILED]
        if missed and report.error is None:
            report.error = f"releases not fetched: {missed}; the next run tries them again"
        if failed:
            return TaskStatus.failed
        if report.stop_reason is not None or missed:
            return TaskStatus.partial
        return TaskStatus.succeeded

    def _stopped(self) -> bool:
        """Whether to leave the work that remains; ask only where some does."""
        reason = self._stop.check_after(progressed=self._progressed)
        if reason is not None:
            self._cut = reason
        return reason is not None

    # -- one release ---------------------------------------------------------------------

    async def _run_release(
        self, request: BandcampReleaseRequest, report: BandcampReport, run: TaskRun
    ) -> None:
        if self._stopped():
            return
        self._progress.set_total(1)
        locator = BandcampLocator(kind=BandcampDocumentKind.release, url=request.url)
        document = await self._fetcher.fetch(locator)
        release = self._parser.parse_release(document)
        if release is None:
            raise BandcampNotFoundError(f"no release found at {request.url}")
        report.account_id = release.account_id
        report.item_type = release.item_type
        report.release_id = release.id
        async with self._uow_factory(run.task.id) as uow:
            await _write_release(uow, release, document, raw=request.store_raw_payloads)
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(release.item_type, release.id, TaskEntityRole.target)],
            )
            run.counters["releases_fetched"] += 1
            await run.commit(uow)
        self._progress.advance()
        self._stop.note_unit()

    # -- search by name ------------------------------------------------------------------

    async def search_accounts(
        self, name: str, *, limit: int | None = None
    ) -> tuple[BandcampSearchHit, ...]:
        """Search Bandcamp accounts live without storing anything."""
        if not name.strip():
            raise BandcampError("Bandcamp search needs a non-empty name")
        hits = await self._search(name, BandcampEntityType.account, limit=limit)
        accounts = [hit for hit in hits or () if hit.kind is BandcampEntityType.account]
        return tuple(accounts[:limit])

    async def _search(
        self,
        query: str,
        kind: BandcampEntityType,
        *,
        run: TaskRun | None = None,
        limit: int | None = None,
    ) -> tuple[BandcampSearchHit, ...] | None:
        """Read a search page by page, up to *limit* hits of *kind*.

        ``None`` when a run is asked to stop between pages, as part of a search must not be
        taken for its answer. A preview has no run and stores nothing, so it keeps what it has.
        """
        found: dict[tuple[BandcampEntityType, int], BandcampSearchHit] = {}
        page_no = 1
        served = 0
        while True:
            if page_no > 1 and self._stopped():
                if run is not None:
                    return None
                break
            document = await self._fetcher.search(query, kind=kind, page=page_no)
            page = self._parser.parse_search_page(document)
            served += len(page.hits)
            if run is not None:
                run.counters["search_hits"] += len(page.hits)
            for hit in page.hits:
                found.setdefault((hit.kind, hit.id), hit)
            if limit is not None and sum(hit.kind is kind for hit in found.values()) >= limit:
                break
            if not page.has_more:
                if served >= SEARCH_RESULT_CAPS[kind]:
                    self._note_capped(query, kind, run)
                break
            if not page.hits:
                break
            page_no += 1
        return tuple(found.values())

    @staticmethod
    def _note_capped(query: str, kind: BandcampEntityType, run: TaskRun | None) -> None:
        if run is not None:
            run.counters[SEARCHES_CAPPED] += 1
        log.warning(
            "bandcamp search reached the result cap; some matches may be omitted",
            query=query,
            kind=kind.value,
            cap=SEARCH_RESULT_CAPS[kind],
        )

    async def _persist_task_params(self, run: TaskRun) -> None:
        async with self._uow_factory(run.task.id) as uow:
            await run.commit(uow)

    async def _resolve_account(
        self,
        name: str,
        kind_word: str,
        *,
        exact: bool,
        account_url: str | None,
        account_id: int | None,
        run: TaskRun,
    ) -> BandcampSearchHit | None:
        """Find the account to collect; ``None`` when stopped while searching for it."""
        resolved_url = run.task.params.get("resolved_account_url")
        resolved_id = run.task.params.get("resolved_account_id")
        if isinstance(resolved_url, str) and resolved_url and isinstance(resolved_id, int):
            host_of(resolved_url)
            return BandcampSearchHit(
                BandcampEntityType.account,
                resolved_id,
                name=name,
                url=resolved_url,
            )
        hit: BandcampSearchHit | None
        if account_url is not None:
            host_of(account_url)
            hit = BandcampSearchHit(
                BandcampEntityType.account,
                account_id or 0,
                name=name,
                url=account_url,
            )
        else:
            hits = await self._search(name, BandcampEntityType.account, run=run)
            if hits is None:
                return None
            if account_id is not None:
                hit = next((candidate for candidate in hits if candidate.id == account_id), None)
            else:
                hit = pick_account(name, hits, prefer_label=kind_word == "label", exact=exact)
            if hit is None or not hit.url:
                suffix = " exactly" if exact else ""
                raise BandcampNotFoundError(
                    f"no Bandcamp {kind_word} named {name!r}{suffix}; list the candidates with "
                    f"`bandcamp search {kind_word}` and choose one with --account-url"
                )
        assert hit is not None
        run.task.params["resolved_account_url"] = hit.url
        if hit.id:
            run.task.params["resolved_account_id"] = hit.id
        await self._persist_task_params(run)
        return hit

    async def _run_label(
        self, request: BandcampLabelRequest, report: BandcampReport, run: TaskRun
    ) -> None:
        if self._stopped():
            return
        account = await self._resolve_account(
            request.name,
            "label",
            exact=request.exact,
            account_url=request.account_url,
            account_id=request.account_id,
            run=run,
        )
        if account is None:
            return
        report.account_id = account.id or None
        await self._run_account(
            BandcampAccountRequest(
                url=account.url,
                force=request.force,
                refresh=request.refresh,
                store_raw_payloads=request.store_raw_payloads,
            ),
            report,
            run,
        )

    async def _run_artist(
        self, request: BandcampArtistRequest, report: BandcampReport, run: TaskRun
    ) -> None:
        if self._stopped():
            return
        account = await self._resolve_account(
            request.name,
            "artist",
            exact=request.exact,
            account_url=request.account_url,
            account_id=request.account_id,
            run=run,
        )
        if account is None:
            return
        report.account_id = account.id or None
        await self._run_account(
            BandcampAccountRequest(
                url=account.url,
                force=request.force,
                refresh=request.refresh,
                store_raw_payloads=request.store_raw_payloads,
            ),
            report,
            run,
        )
        if self._stopped():
            return
        try:
            own_host = host_of(account.url)
        except ScraperError:
            own_host = ""
        await self._search_external_releases(
            request, run, report.account_id or account.id, own_host
        )

    async def _external_hits(
        self,
        request: BandcampArtistRequest,
        run: TaskRun,
        own_account_id: int,
        own_account_host: str = "",
    ) -> tuple[BandcampSearchHit, ...] | None:
        cached = run.task.params.get(ARTIST_RELEASES_PARAM)
        if isinstance(cached, list):
            parsed = [hit for raw in cached if (hit := search_hit_from_dict(raw)) is not None]
            return tuple(parsed)
        found: list[BandcampSearchHit] = []
        seen: set[tuple[BandcampItemType, int]] = set()
        for entity_kind in (BandcampEntityType.album, BandcampEntityType.track):
            if self._stopped():
                return None
            hits = await self._search(request.name, entity_kind, run=run)
            if hits is None:
                return None
            for hit in hits:
                if _served_by(hit, own_account_host):
                    continue
                if not external_hit(
                    request.name,
                    entity_kind,
                    hit,
                    own_account_id,
                    strict=request.strict,
                    with_features=request.with_features,
                ):
                    continue
                key = (BandcampItemType(entity_kind.value), hit.id)
                if key in seen:
                    continue
                seen.add(key)
                found.append(hit)
        run.task.params[ARTIST_RELEASES_PARAM] = [search_hit_dict(hit) for hit in found]
        await self._persist_task_params(run)
        return tuple(found)

    async def _search_external_releases(
        self,
        request: BandcampArtistRequest,
        run: TaskRun,
        own_account_id: int,
        own_account_host: str = "",
    ) -> None:
        hits = await self._external_hits(request, run, own_account_id, own_account_host)
        if hits is None:
            return
        if hits:
            self._progress_total += len(hits)
            self._progress.set_total(self._progress_total)
        for hit in hits:
            item_type = BandcampItemType(hit.kind.value)
            if not await self._fetch_search_release(hit, item_type, request, run):
                return

    async def _stored_release(
        self, run: TaskRun, item_type: BandcampItemType, release_id: int
    ) -> BandcampRelease | None:
        async with self._uow_factory(run.task.id) as uow:
            return await uow.bandcamp.get_release(item_type, release_id)

    @staticmethod
    def _current_release(stored: BandcampRelease | None, task: ScrapeTask) -> bool:
        """Whether there is nothing to ask for: stored or gone, and ``--force`` not owed.

        ``--force`` is read from the task, as a resumed request no longer carries it, and is
        owed for what was last asked about before the task started.
        """
        if stored is None:
            return False
        if stored.gone_at is not None:
            answered = stored.gone_at
        elif not stored.is_stub and stored.fetched_at is not None:
            answered = stored.fetched_at
        else:
            return False
        return not task.params.get("force") or answered >= task.started_at

    async def _record_failure(self, run: TaskRun, release_id: int, exc: ScraperError) -> None:
        """Count a release that could not be fetched; re-raise when too many fail in a row."""
        log.warning("could not fetch release", release_id=release_id, error=str(exc))
        run.counters[RELEASES_FAILED] += 1
        async with self._uow_factory(run.task.id) as uow:
            await run.commit(uow)
        self._progressed = True
        self._progress.advance()
        # A redirect loop is the site's lasting answer for this release. Counting it towards
        # the run of failures would stop every run at the same place.
        if isinstance(exc, BandcampRedirectError):
            return
        self._failures += 1
        if self._failures == MAX_CONSECUTIVE_FAILURES:
            raise exc

    async def _mark_search_gone(
        self,
        hit: BandcampSearchHit,
        item_type: BandcampItemType,
        stored: BandcampRelease | None,
        run: TaskRun,
    ) -> None:
        """Count a searched release the source no longer has, and remember it if possible.

        Remembering needs the seller, which a search hit does not name. With none known,
        nothing is stored, at the cost of asking again in a later run.
        """
        async with self._uow_factory(run.task.id) as uow:
            seller_id = hit.account_id
            if seller_id is None and stored is not None:
                seller_id = stored.account_id
            if seller_id is None:
                seller = await uow.bandcamp.get_account_by_host(host_of(hit.url))
                seller_id = seller.id if seller is not None else None
            if seller_id is not None:
                if stored is None:
                    await uow.bandcamp.upsert_release(
                        BandcampRelease(
                            item_type=item_type,
                            id=hit.id,
                            account_id=seller_id,
                            title=hit.name,
                            artist=hit.account_name,
                            url=hit.url,
                            is_stub=True,
                        )
                    )
                await uow.bandcamp.mark_gone(item_type, hit.id)
                await uow.provenance.link_entities(
                    run.task.id,
                    [bandcamp_release(item_type, hit.id, TaskEntityRole.member)],
                )
            run.counters["releases_gone"] += 1
            await run.commit(uow)
        self._progressed = True
        self._progress.advance()

    async def _fetch_search_release(
        self,
        hit: BandcampSearchHit,
        item_type: BandcampItemType,
        request: BandcampArtistRequest,
        run: TaskRun,
    ) -> bool:
        """Store or link one searched release. False when the run was asked to stop."""
        if not hit.url:
            return True
        stored = await self._stored_release(run, item_type, hit.id)
        is_feature = artist_match(request.name, hit) == "feature"
        if self._current_release(stored, run.task):
            async with self._uow_factory(run.task.id) as uow:
                await uow.provenance.link_entities(
                    run.task.id,
                    [bandcamp_release(item_type, hit.id, TaskEntityRole.member)],
                )
                run.counters["releases_skipped"] += 1
                # Stored by a walk or a release command, which cannot tell a feature.
                if (
                    is_feature
                    and stored is not None
                    and not (stored.is_stub or stored.gone_at or stored.is_feature)
                ):
                    await uow.bandcamp.mark_feature(item_type, hit.id)
                    run.counters["feature_releases"] += 1
                await run.commit(uow)
            self._progress.advance()
            return True
        if self._stopped():
            return False
        locator = BandcampLocator(
            kind=BandcampDocumentKind.release,
            url=hit.url,
            item_type=item_type,
            item_id=hit.id,
        )
        try:
            fetched = await self._fetch_release(locator)
        except QuotaExhaustedError, BandcampBlockedError:
            raise
        except ScraperError as exc:
            await self._record_failure(run, hit.id, exc)
            return True
        self._failures = 0
        release, document = fetched if fetched is not None else (None, None)
        if release is not None and is_feature:
            release = replace(release, is_feature=True)
        if release is None or document is None:
            await self._mark_search_gone(hit, item_type, stored, run)
            return True
        async with self._uow_factory(run.task.id) as uow:
            await _write_release(uow, release, document, raw=request.store_raw_payloads)
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(release.item_type, release.id, TaskEntityRole.member)],
            )
            run.counters["releases_fetched"] += 1
            run.counters["external_releases"] += 1
            if release.is_feature:
                run.counters["feature_releases"] += 1
            await run.commit(uow)
        self._progressed = True
        self._progress.advance()
        self._stop.note_unit()
        return True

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
                # A restart is a refresh too, so a resume must not re-open the listing for it.
                if request.refresh:
                    run.counters[REFRESHED] += 1
                await run.commit(uow)
        elif request.refresh:
            async with self._uow_factory(run.task.id) as uow:
                await uow.bandcamp.refresh_listing(account.id)
                run.counters[REFRESHED] += 1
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
        # The host asked for, not the one a redirect led to: it is what the next run looks up.
        account = replace(parsed, host=host)
        async with self._uow_factory(run.task.id) as uow:
            await uow.bandcamp.upsert_accounts([account])
            if request.store_raw_payloads:
                await uow.bandcamp.upsert_raw_payloads(
                    [BandcampRawPayload(BandcampEntityType.account, account.id, document)]
                )
            await self._link_target(uow, run, account)
            run.counters["account_fetched"] += 1
            await run.commit(uow)
        self._progressed = True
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
        seen: set[tuple[BandcampItemType, int]] = set()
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
            # A page with nothing new ends the listing whatever it claims: a source that
            # ignores the page number would otherwise never end.
            keys = {listed.key for listed in listing.releases}
            has_more = listing.has_more and not keys <= seen
            seen |= keys
            async with self._uow_factory(run.task.id) as uow:
                await uow.bandcamp.record_listing_page(
                    account_id,
                    listing.releases,
                    page=recorded_page,
                    total_pages=listing.total_pages,
                    has_more=has_more,
                )
                await run.commit(uow)
            self._progressed = True
            if not has_more:
                return True
            page += 1

    async def _fetch_releases(
        self, request: BandcampAccountRequest, account_id: int, run: TaskRun
    ) -> None:
        """Fetch what is due, one release per commit, stepping over the ones that fail.

        A failed release stays due for the next run; ``after`` keeps this one moving past it.
        """
        async with self._uow_factory(run.task.id) as uow:
            listed_due = await uow.bandcamp.unfetched_releases(account_id)
        self._progress_total = report_fetching(self._progress, run.task, len(listed_due))
        after: tuple[BandcampItemType, int] | None = None
        while True:
            async with self._uow_factory(run.task.id) as uow:
                due = await uow.bandcamp.unfetched_releases(
                    account_id, after=after, limit=self._release_batch
                )
            if not due:
                return
            for listed in due:
                if self._stopped():
                    return
                after = listed.key
                try:
                    fetched = await self._fetch_listed(listed)
                except QuotaExhaustedError, BandcampBlockedError:
                    raise
                except ScraperError as exc:
                    await self._record_failure(run, listed.id, exc)
                    continue
                self._failures = 0
                await self._store_listed(request, listed, fetched, run)

    async def _fetch_release(
        self, locator: BandcampLocator
    ) -> tuple[BandcampRelease, BandcampDocument] | None:
        """Fetch the release the locator names; ``None`` when the source does not have it."""
        try:
            document = await self._fetcher.fetch(locator)
        except BandcampNotFoundError:
            return None
        release = self._parser.parse_release(document)
        if release is None:
            return None
        if release.key != (locator.item_type, locator.item_id):
            # Never store one key's data under another, and never ask for it again.
            log.warning("bandcamp answered with another release", asked=locator.item_id)
            return None
        return release, document

    async def _fetch_listed(
        self, listed: ListedRelease
    ) -> tuple[BandcampRelease, BandcampDocument] | None:
        if not listed.url:
            raise BandcampError(
                f"{listed.item_type.value} {listed.id} was listed without a URL, so it cannot be "
                "fetched; the parser must give one for every listed release"
            )
        return await self._fetch_release(
            BandcampLocator(
                kind=BandcampDocumentKind.release,
                url=listed.url,
                item_type=listed.item_type,
                item_id=listed.id,
            )
        )

    async def _store_listed(
        self,
        request: BandcampAccountRequest,
        listed: ListedRelease,
        fetched: tuple[BandcampRelease, BandcampDocument] | None,
        run: TaskRun,
    ) -> None:
        async with self._uow_factory(run.task.id) as uow:
            if fetched is None:
                await uow.bandcamp.mark_gone(listed.item_type, listed.id)
                run.counters["releases_gone"] += 1
            else:
                release, document = fetched
                await _write_release(uow, release, document, raw=request.store_raw_payloads)
                run.counters["releases_fetched"] += 1
            # A member: it was listed, perhaps by an earlier task.
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(listed.item_type, listed.id, TaskEntityRole.member)],
            )
            await run.commit(uow)
        self._progressed = True
        self._progress.advance()
        if fetched is not None:
            self._stop.note_unit()
