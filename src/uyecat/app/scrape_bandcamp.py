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

from uyecat.app.progress import NullProgressReporter
from uyecat.app.source_task_scope import bandcamp_account, bandcamp_release
from uyecat.app.stop import MAX_CONSECUTIVE_FAILURES, StopController, StopReason
from uyecat.app.tasks import (
    REFRESHED,
    RESTARTED,
    TaskRun,
    describe_safely,
    guard_task,
    reopen,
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
    InvalidBandcampUrlError,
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
from uyecat.domain.normalization import normalize_name
from uyecat.domain.ports import ProgressReporter

log = structlog.get_logger(__name__)

# The public search endpoint returns at most this many results per filter; reaching it may
# mean some releases were left out, so the run logs a warning rather than pretending otherwise.
SEARCH_RESULT_CAP = 50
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


def _pick_account(
    name: str, hits: Sequence[BandcampSearchHit], *, prefer_label: bool, exact: bool = False
) -> BandcampSearchHit | None:
    """Choose the account hit that carries *name*, or none: a stranger is never collected.

    An equal name beats a containing one; among equals, the kind asked for is preferred but
    not required, as a real label may not be flagged as one.
    """
    key = normalize_name(name)
    # A name such as "!!!" normalizes to nothing, so it can only be compared as typed.
    fold: Callable[[str], str] = normalize_name if key else lambda raw: raw.strip().casefold()
    contains = bool(key) and not exact
    key = key or fold(name)
    ranked: list[tuple[tuple[bool, bool], BandcampSearchHit]] = []
    for hit in hits:
        candidate = fold(hit.name)
        if hit.kind is not BandcampEntityType.account or not candidate:
            continue
        if candidate == key or (contains and (key in candidate or candidate in key)):
            ranked.append(((candidate != key, hit.is_label is not prefer_label), hit))
    return min(ranked, key=lambda item: item[0])[1] if ranked else None


def _search_hit_dict(hit: BandcampSearchHit) -> dict[str, Any]:
    return {
        "kind": hit.kind.value,
        "id": hit.id,
        "name": hit.name,
        "url": hit.url,
        "account_id": hit.account_id,
        "account_name": hit.account_name,
        "album_id": hit.album_id,
        "album_name": hit.album_name,
        "is_label": hit.is_label,
        "location": hit.location,
    }


def _search_hit_from_dict(raw: object) -> BandcampSearchHit | None:
    if not isinstance(raw, dict):
        return None
    try:
        kind = BandcampEntityType(str(raw["kind"]))
        hit_id = int(raw["id"])
    except (KeyError, ValueError, TypeError):
        return None
    account_id = raw.get("account_id")
    album_id = raw.get("album_id")
    return BandcampSearchHit(
        kind=kind,
        id=hit_id,
        name=str(raw.get("name") or ""),
        url=str(raw.get("url") or ""),
        account_id=int(account_id) if isinstance(account_id, int) else None,
        account_name=str(raw.get("account_name") or ""),
        album_id=int(album_id) if isinstance(album_id, int) else None,
        album_name=str(raw.get("album_name") or ""),
        is_label=bool(raw.get("is_label")),
        location=str(raw.get("location") or ""),
    )


def _artist_match(name: str, hit: BandcampSearchHit) -> str | None:
    """Classify how a search hit names the artist: main, collaboration or feature."""
    key = normalize_name(name)
    if not key:
        return None
    account = normalize_name(hit.account_name)
    if account == key:
        return "main"
    if account and key in account:
        return "collaboration"
    title = normalize_name(f"{hit.name} {hit.album_name}")
    if key in title:
        return "feature"
    return None


def _external_hit(
    name: str,
    entity_kind: BandcampEntityType,
    hit: BandcampSearchHit,
    own_account_id: int,
    *,
    strict: bool,
    with_features: bool,
) -> bool:
    if (
        hit.kind is not entity_kind
        or (entity_kind is BandcampEntityType.track and hit.album_id is not None)
        or hit.account_id == own_account_id
        or not hit.url
    ):
        return False
    match = _artist_match(name, hit)
    allowed = (
        ("main",)
        if strict
        else ("main", "collaboration", "feature")
        if with_features
        else ("main", "collaboration")
    )
    return match in allowed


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
    ) -> BandcampReport:
        try:
            if validate_url:
                host_of(report.url)
            elif not report.url.strip():
                raise BandcampError("Bandcamp search needs a non-empty name")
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
        missed = run.counters[RELEASES_FAILED]
        if missed and report.error is None:
            report.error = f"releases not fetched: {missed}; the next run tries them again"
        if failed:
            return TaskStatus.failed
        if report.stop_reason is not None or missed:
            return TaskStatus.partial
        return TaskStatus.succeeded

    def _stopped(self) -> bool:
        return self._stop.check() is not None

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
        self._progress.advance()
        self._stop.note_unit()

    # -- search by name ------------------------------------------------------------------

    async def search_accounts(self, name: str) -> tuple[BandcampSearchHit, ...]:
        """Search Bandcamp accounts live without storing anything."""
        if not name.strip():
            raise BandcampError("Bandcamp search needs a non-empty name")
        document = await self._fetcher.search(name, kind=BandcampEntityType.account)
        return tuple(
            hit
            for hit in self._parser.parse_search(document)
            if hit.kind is BandcampEntityType.account
        )

    async def _search(
        self,
        query: str,
        kind: BandcampEntityType | None = None,
        *,
        run: TaskRun | None = None,
    ) -> tuple[BandcampSearchHit, ...]:
        document = await self._fetcher.search(query, kind=kind)
        hits = self._parser.parse_search(document)
        if run is not None:
            run.counters["search_hits"] += len(hits)
        if len(hits) >= SEARCH_RESULT_CAP:
            log.warning(
                "bandcamp search reached the result cap; some matches may be omitted",
                query=query,
                kind=kind.value if kind is not None else "all",
                cap=SEARCH_RESULT_CAP,
            )
        return hits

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
    ) -> BandcampSearchHit:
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
            if account_id is not None:
                hit = next((candidate for candidate in hits if candidate.id == account_id), None)
            else:
                hit = _pick_account(name, hits, prefer_label=kind_word == "label", exact=exact)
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
        await self._search_external_releases(request, run, report.account_id or account.id)

    async def _external_hits(
        self, request: BandcampArtistRequest, run: TaskRun, own_account_id: int
    ) -> tuple[BandcampSearchHit, ...] | None:
        cached = run.task.params.get("artist_releases")
        if isinstance(cached, list):
            parsed = [hit for raw in cached if (hit := _search_hit_from_dict(raw)) is not None]
            return tuple(parsed)
        found: list[BandcampSearchHit] = []
        seen: set[tuple[BandcampItemType, int]] = set()
        for entity_kind in (BandcampEntityType.album, BandcampEntityType.track):
            if self._stopped():
                return None
            for hit in await self._search(request.name, entity_kind, run=run):
                if not _external_hit(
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
        run.task.params["artist_releases"] = [_search_hit_dict(hit) for hit in found]
        await self._persist_task_params(run)
        return tuple(found)

    async def _search_external_releases(
        self, request: BandcampArtistRequest, run: TaskRun, own_account_id: int
    ) -> None:
        hits = await self._external_hits(request, run, own_account_id)
        if hits is None:
            return
        if hits:
            self._progress_total = max(
                self._progress_total, run.counters.get("releases_listed", 0)
            ) + len(hits)
            self._progress.set_total(self._progress_total)
        for hit in hits:
            if self._stopped():
                return
            item_type = BandcampItemType(hit.kind.value)
            await self._fetch_search_release(hit, item_type, request, run, own_account_id)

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
        self._progress.advance()
        self._failures += 1
        if self._failures == MAX_CONSECUTIVE_FAILURES:
            raise exc

    async def _mark_search_gone(
        self,
        hit: BandcampSearchHit,
        item_type: BandcampItemType,
        stored: BandcampRelease | None,
        seller_id: int,
        run: TaskRun,
    ) -> None:
        stub = BandcampRelease(
            item_type=item_type,
            id=hit.id,
            account_id=seller_id,
            title=hit.name,
            artist=hit.account_name,
            url=hit.url,
            is_stub=True,
        )
        async with self._uow_factory(run.task.id) as uow:
            if stored is None:
                await uow.bandcamp.upsert_release(stub)
            await uow.bandcamp.mark_gone(item_type, hit.id)
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(item_type, hit.id, TaskEntityRole.member)],
            )
            run.counters["releases_gone"] += 1
            await run.commit(uow)
        self._progress.advance()

    async def _fetch_search_release(
        self,
        hit: BandcampSearchHit,
        item_type: BandcampItemType,
        request: BandcampArtistRequest,
        run: TaskRun,
        own_account_id: int,
    ) -> None:
        if not hit.url:
            return
        stored = await self._stored_release(run, item_type, hit.id)
        if self._current_release(stored, run.task):
            async with self._uow_factory(run.task.id) as uow:
                await uow.provenance.link_entities(
                    run.task.id,
                    [bandcamp_release(item_type, hit.id, TaskEntityRole.member)],
                )
                run.counters["releases_skipped"] += 1
                await run.commit(uow)
            self._progress.advance()
            return
        locator = BandcampLocator(
            kind=BandcampDocumentKind.release,
            url=hit.url,
            item_type=item_type,
            item_id=hit.id,
        )
        try:
            fetched = await self._fetch_release(locator)
        except (QuotaExhaustedError, BandcampBlockedError):
            raise
        except ScraperError as exc:
            await self._record_failure(run, hit.id, exc)
            return
        self._failures = 0
        release, document = fetched if fetched is not None else (None, None)
        is_feature = _artist_match(request.name, hit) == "feature"
        if release is not None and is_feature:
            release = replace(release, is_feature=True)
        seller_id = hit.account_id if hit.account_id is not None else own_account_id
        if release is None or document is None:
            await self._mark_search_gone(hit, item_type, stored, seller_id, run)
            return
        async with self._uow_factory(run.task.id) as uow:
            await uow.bandcamp.upsert_release(release)
            if request.store_raw_payloads:
                await uow.bandcamp.upsert_raw_payloads(
                    [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
                )
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(release.item_type, release.id, TaskEntityRole.member)],
            )
            run.counters["releases_fetched"] += 1
            run.counters["external_releases"] += 1
            if release.is_feature:
                run.counters["feature_releases"] += 1
            await run.commit(uow)
        self._progress.advance()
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
                self._progress_total = max(self._progress_total, run.counters["releases_listed"])
                self._progress.set_total(self._progress_total)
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
        """Fetch what is due, one release per commit, stepping over the ones that fail.

        A failed release stays due for the next run; ``after`` keeps this one moving past it.
        """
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
                except (QuotaExhaustedError, BandcampBlockedError):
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
                await uow.bandcamp.upsert_release(release)
                if request.store_raw_payloads:
                    await uow.bandcamp.upsert_raw_payloads(
                        [BandcampRawPayload(_entity_type(release.item_type), release.id, document)]
                    )
                run.counters["releases_fetched"] += 1
            # A member: it was listed, perhaps by an earlier task.
            await uow.provenance.link_entities(
                run.task.id,
                [bandcamp_release(listed.item_type, listed.id, TaskEntityRole.member)],
            )
            await run.commit(uow)
        self._progress.advance()
        if fetched is not None:
            self._stop.note_unit()
