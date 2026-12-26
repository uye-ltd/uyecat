"""How each source is asked for a preview: a few requests, through the gateways of the scans."""

import math
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Final
from uuid import uuid4

from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.estimates import (
    ReadRates,
    estimate_label_requests,
)
from uyecat.domain.bandcamp import (
    BandcampDocumentKind,
    BandcampEntityType,
    BandcampLocator,
    host_of,
)
from uyecat.domain.bandcamp_ports import (
    BandcampFetcher,
    BandcampParser,
)
from uyecat.domain.discogs import (
    DiscogsTarget,
    parse_discogs_url,
)
from uyecat.domain.discogs_ports import (
    DiscogsGateway,
)
from uyecat.domain.errors import (
    NotAuthorizedError,
    ScraperError,
)
from uyecat.domain.models import (
    AlbumGroup,
    Artist,
    ArtistReference,
    CatalogShape,
    Image,
    ScrapeTask,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyecat.domain.normalization import (
    strip_disambiguation,
)
from uyecat.domain.ports import (
    CatalogGateway,
    LibraryGateway,
    RequestMeter,
    UnitOfWorkFactory,
)
from uyemanager.app.deepen import (
    survey,
)
from uyemanager.app.queries import (
    requests_per_artist,
)
from uyemanager.app.resume import (
    deepen_request,
)
from uyemanager.jobs.goals import (
    SubjectKind,
)
from uyemanager.jobs.models import (
    Goal,
    JobRequest,
    Subject,
)
from uyemanager.jobs.planner import (
    plan,
)
from uyemanager.jobs.preview import (
    Cost,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)

CANDIDATES: Final = 10
# Past these a listing is not read on: the answer becomes "at least".
_MOST_RELEASES: Final = 1000
_MOST_SEARCH_PAGES: Final = 5
_LISTING_PAGE: Final = 100
_DISCOGS_IMAGES: Final = "https://i.discogs.com/"


class SpotifyPreview:
    """*library* reads as the user, *gateway* needs no login."""

    def __init__(
        self,
        gateway: CatalogGateway,
        library: LibraryGateway,
        uow_factory: UnitOfWorkFactory,
        *,
        meters: Sequence[RequestMeter],
        parse_artist: Callable[[str], ArtistReference],
        parse_playlist: Callable[[str], str],
        defaults: ScrapeRequest,
        rates: ReadRates,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._gateway = gateway
        self._library = library
        self._uow_factory = uow_factory
        self._meters = meters
        self._parse_artist = parse_artist
        self._parse_playlist = parse_playlist
        self._defaults = defaults
        self._rates = rates
        self._clock = clock

    @property
    def request_count(self) -> int:
        return sum(meter.request_count for meter in self._meters)

    async def find(self, kind: SubjectKind, query: str) -> Sequence[Subject]:
        if kind is SubjectKind.me:
            user = await self._library.current_user_id()
            return [Subject(user, user, f"https://open.spotify.com/user/{user}")]
        if kind is SubjectKind.playlist:
            playlist = (await self._library.get_playlist(self._parse_playlist(query))).value
            key = playlist.source_id.value
            return [
                Subject(
                    key,
                    playlist.name,
                    f"https://open.spotify.com/playlist/{key}",
                    f"{playlist.total_tracks} tracks by {playlist.owner_name or 'unknown'}",
                )
            ]
        if kind is SubjectKind.label:
            # There are no labels to choose from, only the text on the releases.
            return [Subject(query, query)]
        reference = self._parse_artist(query)
        if reference.artist_id:
            return [_spotify_artist((await self._gateway.get_artist(reference.artist_id)).value)]
        artists = await self._gateway.search_artists(reference.query or query, CANDIDATES)
        return [_spotify_artist(artist) for artist in artists]

    async def cost(self, request: JobRequest, settings: ScanSettings) -> Cost:
        options = request.options[TaskSource.spotify]
        full_tracks = bool(options.get("full_tracks"))
        if request.goal is Goal.label_releases:
            first, last = options["year_from"], options["year_to"]
            years = (first, last) if isinstance(first, int) and isinstance(last, int) else None
            label = request.subjects[TaskSource.spotify].key
            return await self._label_cost(label, years, full_tracks)
        if request.goal in {Goal.artist_releases, Goal.artist_appearances}:
            groups = options.get("include_groups")
            chosen = groups if isinstance(groups, tuple) else tuple(AlbumGroup)
            artist = request.subjects[TaskSource.spotify].key
            return await self._artist_cost(artist, [AlbumGroup(g) for g in chosen], full_tracks)
        return await self._set_cost(request, settings)

    async def _artist_cost(
        self, artist: str, groups: Sequence[AlbumGroup], full_tracks: bool
    ) -> Cost:
        listed: Counter[AlbumGroup] = Counter()
        more = False
        async for link in self._gateway.iter_artist_albums(artist, groups):
            if listed.total() == _MOST_RELEASES:
                more = True
                break
            listed[link.album_group] += 1
        size = self._rates.album_page_size
        pages = sum(max(1, math.ceil(listed[group] / size)) for group in groups)
        if not listed:
            return Cost(1 + pages)
        shape = CatalogShape(walked_artists=1, album_edges=listed.total(), listing_requests=pages)
        requests = requests_per_artist(shape, self._rates, full_tracks=full_tracks)
        return Cost(None if requests is None else math.ceil(requests), at_least=more)

    async def _label_cost(
        self, label: str, years: tuple[int, int] | None, full_tracks: bool
    ) -> Cost:
        found = pages = 0
        more = False
        async for page in self._gateway.iter_label_albums(label, years=years):
            if pages == _MOST_SEARCH_PAGES:
                more = True
                break
            pages += 1
            found += len(page.source_ids)
        requests = estimate_label_requests(
            found, self._rates, search_requests=pages, full_tracks=full_tracks
        )
        return Cost(requests, at_least=more)

    async def _set_cost(self, request: JobRequest, settings: ScanSettings) -> Cost:
        """Price the artists known from earlier scans; without one nothing is known."""
        steps = plan(uuid4(), request, settings=settings, defaults=self._defaults)
        deepen = next((step for step in steps if step.kind is TaskKind.deepen), None)
        if deepen is None:
            return Cost()
        now = self._clock()
        task = ScrapeTask(
            uuid4(), TaskKind.deepen, TaskStatus.running, now, params=dict(deepen.params)
        )
        walk = deepen_request(task, self._defaults)
        async with self._uow_factory() as uow:
            estimate = await survey(uow, walk, now - walk.stale_after, self._rates)
        return Cost(estimate.requests if estimate.artists else None, at_least=True)


class DiscogsPreview:
    def __init__(self, gateway: DiscogsGateway, *, meter: RequestMeter, problem: str = "") -> None:
        self._gateway = gateway
        self._meter = meter
        self._problem = problem

    @property
    def request_count(self) -> int:
        return self._meter.request_count

    async def find(self, kind: SubjectKind, query: str) -> Sequence[Subject]:
        self._check()
        target = DiscogsTarget(kind.value)
        if link := parse_discogs_url(query):
            found, key = link
            if found is not target:
                raise ScraperError(f"this is the page of a Discogs {found}, not of a {target}")
            get = (
                self._gateway.get_artist
                if target is DiscogsTarget.artist
                else self._gateway.get_label
            )
            return [_discogs_subject(target, key, (await get(key)).value.name)]
        hits = await self._gateway.search(target, query, limit=CANDIDATES)
        return [_discogs_subject(target, hit.id, hit.title, hit.thumb) for hit in hits]

    async def cost(self, request: JobRequest, settings: ScanSettings) -> Cost:  # noqa: ARG002
        """Price the first page of the listing and, by it, the others.

        A master takes a request for the list of its editions and one for each edition. How many
        it has shows only then, and at least one is certain.
        """
        self._check()
        key = int(request.subjects[TaskSource.discogs].key)
        if request.goal is Goal.label_releases:
            page = await self._gateway.label_releases_page(key, 1, per_page=_LISTING_PAGE)
        else:
            page = await self._gateway.artist_releases_page(key, 1, per_page=_LISTING_PAGE)
        if page is None:
            return Cost(1)
        roles_matter = request.goal is Goal.artist_releases
        releases = sum(not roles_matter or r.role == "Main" for r in page.releases)
        masters = sum(not roles_matter or m.role == "Main" for m in page.masters)
        pages = max(1, page.total_pages)
        # The last page may hold a single item.
        items = (releases + 2 * masters) * max(1, pages - 1)
        return Cost(1 + pages + items, at_least=masters > 0 or pages > 1)

    def _check(self) -> None:
        if self._problem:
            raise NotAuthorizedError(self._problem)


class BandcampPreview:
    def __init__(self, fetcher: BandcampFetcher, parser: BandcampParser) -> None:
        self._fetcher = fetcher
        self._parser = parser

    @property
    def request_count(self) -> int:
        return self._fetcher.request_count

    async def find(self, kind: SubjectKind, query: str) -> Sequence[Subject]:
        self._fetcher.check_ready()
        if kind is SubjectKind.bandcamp_release:
            return await self._release(query)
        if kind is SubjectKind.bandcamp_account or query.startswith(("http://", "https://")):
            return await self._account(query)
        document = await self._fetcher.search(query, kind=BandcampEntityType.account)
        hits = [
            hit
            for hit in self._parser.parse_search_page(document).hits
            if hit.kind is BandcampEntityType.account and hit.url
        ]
        hits.sort(key=lambda hit: hit.is_label is not (kind is SubjectKind.label))
        return [
            Subject(hit.url, hit.name, hit.url, _account_detail(hit.is_label, hit.location))
            for hit in hits[:CANDIDATES]
        ]

    async def _account(self, url: str) -> list[Subject]:
        home = f"https://{host_of(url)}"
        locator = BandcampLocator(BandcampDocumentKind.account, home)
        account = self._parser.parse_account(await self._fetcher.fetch(locator))
        if account is None:
            return []
        detail = _account_detail(account.is_label, account.location)
        return [Subject(home, account.name, home, detail)]

    async def _release(self, url: str) -> list[Subject]:
        host_of(url)
        locator = BandcampLocator(BandcampDocumentKind.release, url)
        release = self._parser.parse_release(await self._fetcher.fetch(locator))
        if release is None:
            return []
        return [Subject(url, f"{release.artist} - {release.title}", url)]

    async def cost(self, request: JobRequest, settings: ScanSettings) -> Cost:  # noqa: ARG002
        if request.goal is Goal.bandcamp_release:
            return Cost(1)
        self._fetcher.check_ready()
        url = request.subjects[TaskSource.bandcamp].key
        locator = BandcampLocator(BandcampDocumentKind.listing, url)
        page = self._parser.parse_listing(await self._fetcher.fetch(locator))
        # The account, its listing, and each release. What the artist has on the pages of others
        # is found by a search the job makes.
        elsewhere = request.goal in {Goal.artist_releases, Goal.artist_appearances}
        return Cost(2 + len(page.releases), at_least=page.has_more or elsewhere)


def _spotify_artist(artist: Artist) -> Subject:
    key = artist.source_id.value
    return Subject(
        key,
        artist.name,
        f"https://open.spotify.com/artist/{key}",
        image_url=_thumbnail(artist.images),
        followers=artist.followers_total,
        genres=artist.genres,
    )


def _thumbnail(images: Sequence[Image]) -> str:
    """Return the smallest of the images."""
    smallest = min(images, key=lambda image: image.width or 0, default=None)
    return smallest.url if smallest else ""


def _discogs_subject(target: DiscogsTarget, key: int, title: str, thumb: str = "") -> Subject:
    """Name it without the number Discogs tells namesakes by, which no other source has."""
    name = strip_disambiguation(title)
    url = f"https://www.discogs.com/{target}/{key}"
    # Without a picture the search answers with a placeholder from another host.
    image = thumb if thumb.startswith(_DISCOGS_IMAGES) else ""
    return Subject(str(key), name, url, title if title != name else "", image)


def _account_detail(is_label: bool, location: str) -> str:
    return ", ".join(part for part in ("label" if is_label else "", location) if part)
