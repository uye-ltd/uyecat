"""Validate stored task parameters and resume through application use cases."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from uyecat.app.dto import (
    ScrapeReport,
    ScrapeRequest,
)
from uyecat.app.estimates import (
    DEFAULT_READ_RATES,
    ReadRates,
)
from uyecat.app.scan_library import (
    OWNED_ONLY_SCOPE,
    ScanLibraryUseCase,
    ScanReport,
    ScanRequest,
)
from uyecat.app.scrape_artist import (
    ScrapeArtistUseCase,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
    BandcampReport,
    ScrapeBandcampUseCase,
)
from uyecat.app.scrape_discogs import (
    DiscogsReport,
    DiscogsRequest,
)
from uyecat.app.scrape_label import (
    LabelReport,
    LabelRequest,
    ScrapeLabelUseCase,
)
from uyecat.app.stop import (
    StopController,
)
from uyecat.app.task_requests import (
    TaskResumeError,
    album_groups_param,
    artist_request,
    bandcamp_request,
    boolean_param,
    check_resumable,
    discogs_request,
    label_request,
    optional_string_param,
    scan_request,
    string_param,
)
from uyecat.app.tasks import (
    FRESH_SINCE,
    fresh_since,
)
from uyecat.domain.models import (
    ArtistReference,
    DeepScope,
    PlaylistFilter,
    ScrapeTask,
    TaskKind,
    TaskSource,
)
from uyecat.domain.ports import (
    CatalogGateway,
    LibraryGateway,
    ProgressReporter,
    UnitOfWorkFactory,
)
from uyemanager.app.deepen import (
    DeepenReport,
    DeepenRequest,
    DeepenUseCase,
)
from uyemanager.app.queries import (
    ShowTaskUseCase,
)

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
    """Load a task and read it back into the request that continues it."""
    return resume_spec((await ShowTaskUseCase(factory).execute(task_id)).task, force, defaults)


def resume_spec(task: ScrapeTask, force: bool, defaults: ScrapeRequest) -> AnyResumeSpec:
    """Read a stored task back into the request that continues it, whatever its source."""
    if task.kind is TaskKind.catalog_build:
        raise TaskResumeError(
            "a catalog build starts over rather than being resumed; run `catalog build`"
        )
    check_resumable(task, force)
    try:
        if task.source is TaskSource.discogs:
            return DiscogsResumeSpec(task, discogs_request(task))
        if task.source is TaskSource.bandcamp:
            return BandcampResumeSpec(task, bandcamp_request(task))
        return decode_spotify(task, defaults)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise TaskResumeError(f"task {task.id} has invalid parameters: {exc}") from exc


def decode_spotify(task: ScrapeTask, defaults: ScrapeRequest) -> ResumeSpec:
    fresh_since(task)  # raises here, before the task is touched, when it cannot be read
    if task.kind in _LIBRARY_KINDS:
        request = scan_request(task, defaults)
        if request.source.task_kind != task.kind:
            raise TaskResumeError("task source does not match its kind")
        scopes = request.source.scopes + ((OWNED_ONLY_SCOPE,) if request.owned_only else ())
        return ResumeSpec(task, request, True, scopes)
    if task.kind is TaskKind.deepen:
        return ResumeSpec(task, deepen_request(task, defaults), True)
    if task.kind is TaskKind.label:
        request_label = label_request(task)
        if request_label.years and request_label.years[0] > request_label.years[1]:
            raise TaskResumeError("label year span is reversed")
        return ResumeSpec(task, request_label)
    if task.kind is TaskKind.artist_catalog:
        return ResumeSpec(task, artist_request(task, defaults))
    raise TaskResumeError(f"unsupported task kind {task.kind}")


async def resume_bandcamp(
    use_case: ScrapeBandcampUseCase, spec: BandcampResumeSpec
) -> BandcampReport:
    request = spec.request
    if isinstance(request, BandcampAccountRequest):
        return await use_case.execute_account(request, existing_task=spec.task)
    if isinstance(request, BandcampArtistRequest):
        return await use_case.execute_artist(request, existing_task=spec.task)
    if isinstance(request, BandcampLabelRequest):
        return await use_case.execute_label(request, existing_task=spec.task)
    return await use_case.execute_release(request, existing_task=spec.task)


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
            # A walk over many artists counts artists, not the releases of each.
            progress=None if isinstance(request, DeepenRequest) else self._progress,
        )
        if isinstance(request, ScrapeRequest):
            return await artist.execute(
                request, existing_task=spec.task, fresh_since=fresh_since(spec.task)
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


def deepen_request(task: ScrapeTask, defaults: ScrapeRequest) -> DeepenRequest:
    params = task.params
    sources = params.get("sources")
    if not isinstance(sources, list):
        raise TaskResumeError(f"task {task.id} has no deepen sources")
    playlists = PlaylistFilter(
        owner_id=optional_string_param(params, "playlist_owner_id", None),
        playlist_id=optional_string_param(params, "playlist_id", None),
    )
    return DeepenRequest(
        sources=tuple(TaskKind(value) for value in sources),
        scope=DeepScope(string_param(params, "scope", None)),
        stale_after=timedelta(days=int(params.get("stale_after_days", 30))),
        market=optional_string_param(params, "market", defaults.market),
        include_groups=album_groups_param(params, defaults.include_groups),
        fetch_tracks=boolean_param(params, "fetch_tracks", defaults.fetch_tracks),
        fetch_full_tracks=boolean_param(params, "fetch_full_tracks", False),
        store_raw_payloads=boolean_param(params, "store_raw_payloads", defaults.store_raw_payloads),
        playlists=playlists if playlists != PlaylistFilter() else None,
        albums_fresh_since=fresh_since(task) if FRESH_SINCE in params else None,
    )


_LIBRARY_KINDS = frozenset(
    {
        TaskKind.followed_artists,
        TaskKind.saved_tracks,
        TaskKind.saved_albums,
        TaskKind.my_playlists,
        TaskKind.playlist,
    }
)
