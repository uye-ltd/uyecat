"""Validate stored task parameters and resume through application use cases."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from uyecat.app.deepen import DeepenReport, DeepenRequest, DeepenUseCase
from uyecat.app.dto import ScrapeReport, ScrapeRequest
from uyecat.app.queries import DEFAULT_READ_RATES, ReadRates, ShowTaskUseCase
from uyecat.app.scan_library import (
    OWNED_ONLY_SCOPE,
    LibrarySource,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from uyecat.app.scrape_artist import ScrapeArtistUseCase
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
    BandcampReport,
)
from uyecat.app.scrape_discogs import (
    TASK_KIND_OF_TARGET,
    DiscogsReport,
    DiscogsRequest,
)
from uyecat.app.scrape_label import LabelReport, LabelRequest, ScrapeLabelUseCase
from uyecat.app.stop import StopController
from uyecat.app.tasks import REFRESHED, RESTARTED
from uyecat.domain.errors import ScraperError
from uyecat.domain.models import (
    AlbumGroup,
    ArtistReference,
    DeepScope,
    ScrapeTask,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyecat.domain.ports import (
    CatalogGateway,
    LibraryGateway,
    ProgressReporter,
    UnitOfWorkFactory,
)


class TaskResumeError(ScraperError):
    """Stored task parameters or state do not permit resuming."""


type ResumeRequest = ScrapeRequest | LabelRequest | ScanRequest | DeepenRequest
type SpotifyResumeReport = ScrapeReport | LabelReport | ScanReport | DeepenReport
type ResumeReport = SpotifyResumeReport | DiscogsReport | BandcampReport


@dataclass(frozen=True, slots=True)
class ResumeSpec:
    """A Spotify task to resume, and the authorization that takes."""

    task: ScrapeTask
    request: ResumeRequest
    user_auth: bool = False
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DiscogsResumeSpec:
    task: ScrapeTask
    request: DiscogsRequest


@dataclass(frozen=True, slots=True)
class BandcampResumeSpec:
    task: ScrapeTask
    request: (
        BandcampAccountRequest
        | BandcampReleaseRequest
        | BandcampArtistRequest
        | BandcampLabelRequest
    )


type AnyResumeSpec = ResumeSpec | DiscogsResumeSpec | BandcampResumeSpec


async def prepare_resume(
    factory: UnitOfWorkFactory, task_id: UUID, force: bool, defaults: ScrapeRequest
) -> AnyResumeSpec:
    """Read a stored task back into the request that continues it, whatever its source."""
    task = (await ShowTaskUseCase(factory).execute(task_id)).task
    if task.kind is TaskKind.catalog_build:
        raise TaskResumeError(
            "a catalog build starts over rather than being resumed; run `catalog build`"
        )
    _check_resumable(task, force)
    try:
        if task.source is TaskSource.discogs:
            return DiscogsResumeSpec(task, _discogs_request(task))
        if task.source is TaskSource.bandcamp:
            return BandcampResumeSpec(task, _bandcamp_request(task))
        return _decode(task, defaults)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise TaskResumeError(f"task {task.id} has invalid parameters: {exc}") from exc


def _decode(task: ScrapeTask, defaults: ScrapeRequest) -> ResumeSpec:
    if task.kind in _LIBRARY_KINDS:
        request = _scan_request(task, defaults)
        if request.source.task_kind != task.kind:
            raise TaskResumeError("task source does not match its kind")
        scopes = request.source.scopes + ((OWNED_ONLY_SCOPE,) if request.owned_only else ())
        return ResumeSpec(task, request, True, scopes)
    if task.kind is TaskKind.deepen:
        return ResumeSpec(task, _deepen_request(task, defaults), True)
    if task.kind is TaskKind.label:
        request_label = _label_request(task)
        if request_label.years and request_label.years[0] > request_label.years[1]:
            raise TaskResumeError("label year span is reversed")
        return ResumeSpec(task, request_label)
    if task.kind is TaskKind.artist_catalog:
        return ResumeSpec(task, _artist_request(task, defaults))
    raise TaskResumeError(f"unsupported task kind {task.kind}")


class ResumeTaskUseCase:
    def __init__(
        self,
        gateway: CatalogGateway,
        library: LibraryGateway,
        factory: UnitOfWorkFactory,
        *,
        parse_reference: Callable[[str], ArtistReference],
        stop: StopController,
        progress: ProgressReporter,
        allow_undocumented: bool,
        rates: ReadRates = DEFAULT_READ_RATES,
    ) -> None:
        self._gateway = gateway
        self._library = library
        self._factory = factory
        self._parse_reference = parse_reference
        self._stop = stop
        self._progress = progress
        self._allow_undocumented = allow_undocumented
        self._rates = rates

    async def execute(self, spec: ResumeSpec) -> SpotifyResumeReport:
        request = spec.request
        artist = ScrapeArtistUseCase(
            self._gateway,
            self._factory,
            parse_reference=self._parse_reference,
            stop=self._stop,
            progress=self._progress,
        )
        if isinstance(request, ScrapeRequest):
            return await artist.execute(
                request, existing_task=spec.task, fresh_since=spec.task.started_at
            )
        if isinstance(request, LabelRequest):
            if not self._allow_undocumented:
                raise TaskResumeError(
                    "resuming a label task requires UYECAT_ALLOW_UNDOCUMENTED=true"
                )
            return await ScrapeLabelUseCase(
                self._gateway, self._factory, stop=self._stop, progress=self._progress
            ).execute(request, existing_task=spec.task)
        if isinstance(request, DeepenRequest):
            return await DeepenUseCase(
                artist,
                self._factory,
                stop=self._stop,
                progress=self._progress,
                rates=self._rates,
            ).execute(request, existing_task=spec.task)
        return await ScanLibraryUseCase(
            self._library,
            self._factory,
            catalog=self._gateway,
            stop=self._stop,
            progress=self._progress,
        ).execute(request, existing_task=spec.task)


def _check_resumable(task: ScrapeTask, force: bool) -> None:
    if task.status is TaskStatus.succeeded:
        raise TaskResumeError(f"task {task.id} already succeeded")
    if task.status is TaskStatus.running and not force:
        raise TaskResumeError(
            f"task {task.id} is running; use --force only if that run has stopped"
        )
    if bool(task.params.get("dry_run")):
        raise TaskResumeError(f"task {task.id} was a dry run and cannot be resumed")


def _discogs_request(task: ScrapeTask) -> DiscogsRequest:
    targets = {kind: target for target, kind in TASK_KIND_OF_TARGET.items()}
    return DiscogsRequest(
        target_type=targets[task.kind],
        target_id=int(task.target or ""),
        force=_restart_pending(task),
        refresh=_refresh_pending(task),
        all_roles=_boolean(task.params, "all_roles", False),
        store_raw_payloads=_boolean(task.params, "store_raw_payloads", True),
    )


def _bandcamp_request(
    task: ScrapeTask,
) -> BandcampAccountRequest | BandcampReleaseRequest | BandcampArtistRequest | BandcampLabelRequest:
    target = task.target or ""
    raw = _boolean(task.params, "store_raw_payloads", True)
    if task.kind is TaskKind.release:
        return BandcampReleaseRequest(target, store_raw_payloads=raw)
    exact = _boolean(task.params, "exact", False)
    account_url = _optional_string(task.params, "account_url", None)
    account_id = _optional_int(task.params, "account_id")
    if task.kind is TaskKind.artist:
        return BandcampArtistRequest(
            target,
            force=_restart_pending(task),
            refresh=_refresh_pending(task),
            store_raw_payloads=raw,
            exact=exact,
            account_url=account_url,
            account_id=account_id,
            strict=_boolean(task.params, "strict", False),
            with_features=_boolean(task.params, "with_features", False),
        )
    if task.kind is TaskKind.label:
        return BandcampLabelRequest(
            target,
            force=_restart_pending(task),
            refresh=_refresh_pending(task),
            store_raw_payloads=raw,
            exact=exact,
            account_url=account_url,
            account_id=account_id,
        )
    return BandcampAccountRequest(
        target,
        force=_restart_pending(task),
        refresh=_refresh_pending(task),
        store_raw_payloads=raw,
    )


def _restart_pending(task: ScrapeTask) -> bool:
    """Whether ``--force`` still has to restart the listing: once per task, not per attempt."""
    return _boolean(task.params, "force", False) and not task.counters.get(RESTARTED)


def _refresh_pending(task: ScrapeTask) -> bool:
    """Whether ``--refresh`` still has to re-open the listing: once per task."""
    return _boolean(task.params, "refresh", False) and not task.counters.get(REFRESHED)


def _artist_request(task: ScrapeTask, defaults: ScrapeRequest) -> ScrapeRequest:
    params = task.params
    return ScrapeRequest(
        reference=task.target or _string(params, "reference", None),
        market=_optional_string(params, "market", defaults.market),
        include_groups=_groups(params, defaults.include_groups),
        fetch_tracks=_boolean(params, "fetch_tracks", defaults.fetch_tracks),
        fetch_full_tracks=_boolean(params, "fetch_full_tracks", defaults.fetch_full_tracks),
        store_raw_payloads=_boolean(params, "store_raw_payloads", defaults.store_raw_payloads),
    )


def _label_request(task: ScrapeTask) -> LabelRequest:
    params = task.params
    years = params.get("years")
    if years is not None and (not isinstance(years, list) or len(years) != _YEAR_RANGE_SIZE):
        raise TaskResumeError(f"task {task.id} has invalid label years")
    return LabelRequest(
        label=_string(params, "label", task.target),
        exact=_boolean(params, "exact", False),
        years=(int(years[0]), int(years[1])) if years else None,
        market=_optional_string(params, "market", None),
        fetch_tracks=_boolean(params, "fetch_tracks", True),
        fetch_full_tracks=_boolean(params, "fetch_full_tracks", True),
        store_raw_payloads=_boolean(params, "store_raw_payloads", True),
    )


def _scan_request(task: ScrapeTask, defaults: ScrapeRequest) -> ScanRequest:
    params = task.params
    return ScanRequest(
        source=LibrarySource(_string(params, "source", None)),
        target=_optional_string(params, "target", task.target),
        owned_only=_boolean(params, "owned_only", False),
        force=_boolean(params, "force", False),
        market=_optional_string(params, "market", defaults.market),
        store_raw_payloads=_boolean(params, "store_raw_payloads", defaults.store_raw_payloads),
        fetch_album_tracks=_boolean(params, "fetch_album_tracks", defaults.fetch_tracks),
    )


def _deepen_request(task: ScrapeTask, defaults: ScrapeRequest) -> DeepenRequest:
    params = task.params
    sources = params.get("sources")
    if not isinstance(sources, list):
        raise TaskResumeError(f"task {task.id} has no deepen sources")
    return DeepenRequest(
        sources=tuple(TaskKind(value) for value in sources),
        scope=DeepScope(_string(params, "scope", None)),
        stale_after=timedelta(days=int(params.get("stale_after_days", 30))),
        market=_optional_string(params, "market", defaults.market),
        include_groups=_groups(params, defaults.include_groups),
        fetch_tracks=_boolean(params, "fetch_tracks", defaults.fetch_tracks),
        fetch_full_tracks=_boolean(params, "fetch_full_tracks", False),
        store_raw_payloads=_boolean(params, "store_raw_payloads", defaults.store_raw_payloads),
    )


def _groups(params: dict[str, Any], fallback: tuple[AlbumGroup, ...]) -> tuple[AlbumGroup, ...]:
    raw = params.get("include_groups")
    if raw is None:
        return fallback
    if not isinstance(raw, list):
        raise TaskResumeError("task has invalid include_groups")
    return tuple(AlbumGroup(value) for value in raw)


def _string(params: dict[str, Any], name: str, fallback: str | None) -> str:
    value = params.get(name, fallback)
    if not isinstance(value, str) or not value:
        raise TaskResumeError(f"task has no valid {name}")
    return value


def _optional_string(params: dict[str, Any], name: str, fallback: str | None) -> str | None:
    value = params.get(name, fallback)
    if value is not None and not isinstance(value, str):
        raise TaskResumeError(f"task has invalid {name}")
    return value


def _optional_int(params: dict[str, Any], name: str) -> int | None:
    value = params.get(name)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise TaskResumeError(f"task has invalid {name}")
    return value


def _boolean(params: dict[str, Any], name: str, fallback: bool) -> bool:
    value = params.get(name, fallback)
    if not isinstance(value, bool):
        raise TaskResumeError(f"task has invalid {name}")
    return value


_LIBRARY_KINDS = frozenset(
    {
        TaskKind.followed_artists,
        TaskKind.saved_tracks,
        TaskKind.saved_albums,
        TaskKind.my_playlists,
        TaskKind.playlist,
    }
)
_YEAR_RANGE_SIZE = 2
