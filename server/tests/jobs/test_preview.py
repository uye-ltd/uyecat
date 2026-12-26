"""Candidates and prices, asked of the sources before a job is made."""

import math
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeLibraryGateway,
    FakeUnitOfWork,
)
from tests.app.fakes_bandcamp import (
    FakeBandcamp,
    full,
)
from tests.app.fakes_discogs import (
    FakeDiscogsGateway,
)
from tests.jobs.fakes import (
    BANDCAMP,
    DEFAULTS,
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeJobDatabase,
    artist_job,
)
from uyecat.app.estimates import (
    ReadRates,
)
from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampEntityType,
    BandcampItemType,
    BandcampListingPage,
    BandcampSearchHit,
)
from uyecat.domain.bandcamp import (
    ListedRelease as BandcampListed,
)
from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsLabel,
    DiscogsSearchHit,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ListingPage,
)
from uyecat.domain.errors import (
    BandcampError,
    CatalogUnavailableError,
    QuotaExhaustedError,
)
from uyecat.domain.models import (
    AlbumGroup,
    Artist,
    ArtistAlbumLink,
    EntityLink,
    EntityType,
    Image,
    Playlist,
    ScrapeTask,
    SearchPage,
    SourceId,
    TaskEntityRole,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyecat.infra.spotify.refs import (
    parse_artist_ref,
    parse_playlist_ref,
)
from uyecat_tests.fakes import (
    FakeGateway,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    InvalidJobError,
    JobRequest,
    Subject,
)
from uyemanager.jobs.preview import (
    Candidates,
    Cost,
    PreviewJobUseCase,
    Problem,
    ProblemKind,
)
from uyemanager.jobs.preview_sources import (
    BandcampPreview,
    DiscogsPreview,
    SpotifyPreview,
)
from uyemanager.jobs.usage import (
    hour_of,
)

BURIAL = "B" * 22
ALL = (SPOTIFY, DISCOGS, BANDCAMP)


def _why(answer: Candidates) -> str:
    assert answer.problem
    return answer.problem.message


class Meter:
    request_count = 0


class World:
    """The three sources, and what is stored of Spotify."""

    def __init__(self) -> None:
        self.spotify = FakeGateway(
            artist=Artist(SourceId(BURIAL), "Burial"),
            search_results=[
                Artist(
                    SourceId(BURIAL),
                    "Burial",
                    followers_total=7,
                    genres=("dubstep",),
                    images=(
                        Image("https://i.scdn.co/image/large", 640, 640),
                        Image("https://i.scdn.co/image/small", 160, 160),
                    ),
                )
            ],
        )
        self.library = FakeLibraryGateway()
        self.stored = FakeCatalogRepository()
        self.discogs = FakeDiscogsGateway(
            artists={42: DiscogsArtist(42, "Burial (2)")},
            labels={9: DiscogsLabel(9, "Hyperdub")},
            search_hits=[
                DiscogsSearchHit(
                    42, DiscogsTarget.artist, "Burial (2)", thumb="https://i.discogs.com/b.jpg"
                ),
                DiscogsSearchHit(
                    9, DiscogsTarget.label, "Hyperdub", thumb="https://st.discogs.com/s.gif"
                ),
            ],
        )
        self.bandcamp = FakeBandcamp()
        self.meter = Meter()
        self.jobs = FakeJobDatabase()

    def preview(self, problem: str = "", *, undocumented: bool = True) -> PreviewJobUseCase:
        spotify = SpotifyPreview(
            self.spotify,
            self.library,
            lambda task_id=None: FakeUnitOfWork(self.stored, task_id=task_id),
            meters=(self.meter,),
            parse_artist=parse_artist_ref,
            parse_playlist=parse_playlist_ref,
            defaults=DEFAULTS,
            rates=ReadRates(),
            clock=Clock(),
        )
        discogs = DiscogsPreview(self.discogs, meter=self.discogs, problem=problem)
        bandcamp = BandcampPreview(self.bandcamp, self.bandcamp)
        return PreviewJobUseCase(
            {SPOTIFY: spotify, DISCOGS: discogs, BANDCAMP: bandcamp},
            self.jobs,
            rates={SPOTIFY: 8, DISCOGS: 1, BANDCAMP: 0.5},
            allow_undocumented=undocumented,
            clock=Clock(),
        )


@pytest.fixture
def world() -> World:
    return World()


def account_hit(name: str, *, is_label: bool = False) -> BandcampSearchHit:
    url = f"https://{name.lower()}.bandcamp.com"
    return BandcampSearchHit(
        BandcampEntityType.account, 1, name, url, is_label=is_label, location="London"
    )


# -- Candidates ----------------------------------------------------------------------------------


async def test_a_name_is_looked_up_in_every_source(world: World) -> None:
    hits = [account_hit("Burials", is_label=True), account_hit("Burial")]
    world.bandcamp.search_hits["Burial"] = hits

    found = await world.preview().find(Goal.artist_releases, ALL, " Burial ")

    page = "https://burial.bandcamp.com"
    assert found[SPOTIFY].found == (
        Subject(
            BURIAL,
            "Burial",
            f"https://open.spotify.com/artist/{BURIAL}",
            image_url="https://i.scdn.co/image/small",
            followers=7,
            genres=("dubstep",),
        ),
    )
    assert found[DISCOGS].found == (
        Subject(
            "42",
            "Burial",
            "https://www.discogs.com/artist/42",
            "Burial (2)",
            "https://i.discogs.com/b.jpg",
        ),
    )
    # People before labels, as an artist was asked for.
    assert [s.name for s in found[BANDCAMP].found] == ["Burial", "Burials"]
    assert found[BANDCAMP].found[0] == Subject(page, "Burial", page, "London")


async def test_a_link_is_read_first_and_its_name_looked_up_in_the_others(world: World) -> None:
    link = "https://www.discogs.com/artist/42-Burial-2"

    found = await world.preview().find(Goal.artist_releases, (SPOTIFY, DISCOGS), link)

    assert [s.key for s in found[DISCOGS].found] == ["42"]
    assert world.discogs.calls == ["artist:42"]
    assert world.spotify.searched == ["Burial"]
    assert list(found) == [SPOTIFY, DISCOGS]


async def test_a_link_no_one_can_read_leaves_no_name(world: World) -> None:
    link = "https://www.discogs.com/label/9-Hyperdub"

    found = await world.preview().find(Goal.artist_releases, (SPOTIFY, DISCOGS), link)

    assert "page of a Discogs label" in _why(found[DISCOGS])
    assert "could not be read" in _why(found[SPOTIFY])
    assert world.spotify.searched == []


async def test_a_source_that_fails_says_why_and_leaves_the_others_be(world: World) -> None:
    world.bandcamp.not_ready = BandcampError("no cookies")
    world.spotify.artist_failure = CatalogUnavailableError("spotify is down")

    found = await world.preview("set a token").find(Goal.artist_releases, ALL, BURIAL)

    assert found == {
        SPOTIFY: Candidates(problem=Problem("spotify is down")),
        DISCOGS: Candidates(problem=Problem("set a token", ProblemKind.login)),
        BANDCAMP: Candidates(problem=Problem("no cookies")),
    }


async def test_labels(world: World) -> None:
    world.bandcamp.search_hits["Hyperdub"] = [
        account_hit("Fan"),
        account_hit("Hyperdub", is_label=True),
    ]
    found = await world.preview().find(Goal.label_releases, ALL, "Hyperdub")

    assert found[SPOTIFY].found == (Subject("Hyperdub", "Hyperdub"),)
    assert [s.key for s in found[DISCOGS].found] == ["9"]
    assert found[BANDCAMP].found[0].detail == "label, London"
    link = "discogs.com/ru/label/9-Hyperdub"
    assert (await world.preview().find(Goal.label_releases, (DISCOGS,), link))[DISCOGS].found


async def test_a_spotify_label_is_refused_without_the_undocumented_search(world: World) -> None:
    preview = world.preview(undocumented=False)
    subjects = {SPOTIFY: Subject("Hyperdub", "Hyperdub")}
    request = JobRequest(Goal.label_releases, (SPOTIFY,), "", subjects)

    found = await preview.find(Goal.label_releases, ALL, "Hyperdub")
    cost = (await preview.cost(request))[SPOTIFY]

    assert found[SPOTIFY].found == ()
    for problem in (found[SPOTIFY].problem, cost.problem):
        assert problem is not None
        assert problem.kind is ProblemKind.disabled
        assert "UYECAT_ALLOW_UNDOCUMENTED" in problem.message
    assert found[DISCOGS].problem is None
    assert world.spotify.label_searches == []


async def test_playlists_and_the_user(world: World) -> None:
    key = "p" * 22
    world.library.playlists = [
        Playlist(SourceId(key), "Mix", owner_id="me", owner_name="Me", total_tracks=9)
    ]
    preview = world.preview()

    found = await preview.find(Goal.playlist, (SPOTIFY,), f"spotify:playlist:{key}")
    me = await preview.find(Goal.own_playlists, (SPOTIFY,))
    name = await preview.find(Goal.playlist, (SPOTIFY,), "Mix")

    (mix,) = found[SPOTIFY].found
    assert (mix.key, mix.name, mix.detail) == (key, "Mix", "9 tracks by Me")
    assert [s.key for s in me[SPOTIFY].found] == ["me"]
    assert "not a playlist" in _why(name[SPOTIFY])
    assert await preview.find(Goal.saved_albums, (SPOTIFY,)) == {}


async def test_bandcamp_pages(world: World) -> None:
    world.bandcamp.account = BandcampAccount(1, is_label=True, name="Hyperdub")
    release = full(BandcampItemType.album, 5, title="Untrue", artist="Burial")
    world.bandcamp.releases[BandcampItemType.album, 5] = release
    preview = world.preview()

    page = "https://hyperdub.bandcamp.com/music"
    account = await preview.find(Goal.bandcamp_account, (BANDCAMP,), page)
    url = "https://x.bandcamp.com/album/5"
    single = await preview.find(Goal.bandcamp_release, (BANDCAMP,), url)
    name = await preview.find(Goal.bandcamp_account, (BANDCAMP,), "Hyperdub")

    home = "https://hyperdub.bandcamp.com"
    assert account[BANDCAMP].found == (Subject(home, "Hyperdub", home, "label"),)
    assert single[BANDCAMP].found == (Subject(url, "Burial - Untrue", url),)
    assert "not an absolute" in _why(name[BANDCAMP])
    world.bandcamp.account = None
    world.bandcamp.releases.clear()
    assert (await preview.find(Goal.bandcamp_account, (BANDCAMP,), page))[BANDCAMP] == Candidates()
    assert (await preview.find(Goal.bandcamp_release, (BANDCAMP,), url))[BANDCAMP] == Candidates()


@pytest.mark.parametrize(
    ("goal", "source", "query", "problem"),
    [
        (Goal.artist_releases, SPOTIFY, "  ", "name or a link"),
        (Goal.playlist, DISCOGS, "x", "discogs cannot"),
        (Goal.playlist, SPOTIFY, "https://discogs.com/artist/1", "link of discogs"),
    ],
)
async def test_questions_that_make_no_sense(
    world: World, goal: Goal, source: TaskSource, query: str, problem: str
) -> None:
    with pytest.raises(InvalidJobError, match=problem):
        await world.preview().find(goal, (source,), query)


async def test_what_a_preview_sends_is_counted(world: World) -> None:
    preview = world.preview()
    world.meter.request_count = 3
    await preview.find(Goal.artist_releases, (SPOTIFY, DISCOGS), "Burial")
    await preview.find(Goal.artist_releases, (DISCOGS,), "Burial")

    hour = hour_of(NOW)
    assert world.jobs.state.usage == {(SPOTIFY, hour, False): 3, (DISCOGS, hour, False): 2}


# -- Prices --------------------------------------------------------------------------------------


def link(number: int, group: AlbumGroup) -> ArtistAlbumLink:
    return ArtistAlbumLink(SourceId("0" * 22), SourceId(f"{number:022}"), group)


async def test_the_price_of_a_spotify_artist_is_counted_from_the_listing(world: World) -> None:
    singles = [link(n, AlbumGroup.single) for n in range(60)]
    world.spotify.links = [*singles, link(99, AlbumGroup.album), link(98, AlbumGroup.appears_on)]

    costs = await world.preview().cost(artist_job(SPOTIFY))

    # The artist; two pages of singles and one of each other group; 61 albums; their tracks.
    requests = 1 + 4 + math.ceil(61 / 20) + math.ceil(61 * 0.25 - 0.25)
    assert costs[SPOTIFY].requests in {requests, requests + 1}
    assert (costs[SPOTIFY].at_least, costs[SPOTIFY].problem) == (False, None)
    assert costs[SPOTIFY].seconds == pytest.approx((costs[SPOTIFY].requests or 0) / 8)

    world.spotify.links = []
    assert (await world.preview().cost(artist_job(SPOTIFY)))[SPOTIFY].requests == 4
    world.spotify.links = [link(n, AlbumGroup.album) for n in range(1200)]
    assert (await world.preview().cost(artist_job(SPOTIFY)))[SPOTIFY].at_least


async def test_a_label_in_spotify_is_searched_only_so_far(world: World) -> None:
    page = SearchPage(tuple(SourceId(f"{n:022}") for n in range(50)))
    subjects = {SPOTIFY: Subject("Hyperdub", "Hyperdub")}
    options = {SPOTIFY: {"year_from": 2004, "year_to": 2006, "full_tracks": False}}
    request = JobRequest(Goal.label_releases, (SPOTIFY,), "", subjects, options=options)

    world.spotify.label_hits["Hyperdub"] = [page] * 2
    small = (await world.preview().cost(request))[SPOTIFY]
    world.spotify.label_hits["Hyperdub"] = [page] * 9
    big = (await world.preview().cost(request))[SPOTIFY]

    assert (small.requests, small.at_least) == (2 + 5, False)
    assert (big.requests, big.at_least) == (5 + 13, True)
    assert world.spotify.label_searches[0] == ("Hyperdub", (2004, 2006))


async def test_a_set_of_artists_is_priced_only_once_it_was_scanned(world: World) -> None:
    listed = JobRequest(Goal.followed_artists, (SPOTIFY,), depth=Depth.listed)
    request = replace(listed, depth=Depth.releases)
    assert (await world.preview().cost(request))[SPOTIFY] == Cost(at_least=True)
    assert (await world.preview().cost(listed))[SPOTIFY] == Cost()

    scan = ScrapeTask(
        id=uuid4(),
        kind=TaskKind.followed_artists,
        status=TaskStatus.succeeded,
        started_at=NOW,
    )
    async with FakeUnitOfWork(world.stored, task_id=scan.id) as uow:
        await uow.tasks.save_task(scan)
        artists = [Artist(SourceId(f"{n:022}"), f"A{n}") for n in range(3)]
        await uow.catalog.upsert_artists(artists)
        links = [EntityLink(artist.source_id, TaskEntityRole.member) for artist in artists]
        await uow.provenance.link_entities(scan.id, EntityType.artist, links)
        await uow.catalog.upsert_artist_album_links([link(1, AlbumGroup.album)])
        await uow.commit()

    cost = (await world.preview().cost(request))[SPOTIFY]
    assert cost.requests is not None
    assert cost.requests % 3 == 0
    assert cost.at_least


async def test_a_discogs_listing_is_priced_by_its_first_page(world: World) -> None:
    page = ListingPage(
        1,
        1,
        releases=(ListedRelease(1, role="Main"), ListedRelease(2, role="Remix")),
        masters=(ListedMaster(7, role="Main"),),
    )
    world.discogs.artist_pages[42] = [page]
    world.discogs.label_pages[42] = [replace(page, total_pages=4, masters=())]
    preview = world.preview()
    own = artist_job(DISCOGS)

    # The artist, the listing, a release, a master with one edition at the least.
    assert (await preview.cost(own))[DISCOGS] == Cost(5, at_least=True, seconds=5)
    every = replace(own, goal=Goal.artist_appearances)
    assert (await preview.cost(every))[DISCOGS].requests == 6
    label = replace(own, goal=Goal.label_releases)
    assert (await preview.cost(label))[DISCOGS] == Cost(1 + 4 + 3 * 2, at_least=True, seconds=11)
    gone = replace(own, subjects={DISCOGS: Subject("1", "x")})
    assert (await preview.cost(gone))[DISCOGS].requests == 1


async def test_bandcamp_is_priced_by_its_listing(world: World) -> None:
    releases = tuple(BandcampListed(BandcampItemType.album, n) for n in range(12))
    world.bandcamp.pages = [BandcampListingPage(releases)]
    preview = world.preview()
    account = replace(artist_job(BANDCAMP), goal=Goal.bandcamp_account)

    assert (await preview.cost(account))[BANDCAMP] == Cost(14, seconds=28)
    assert (await preview.cost(artist_job(BANDCAMP)))[BANDCAMP].at_least
    release = replace(account, goal=Goal.bandcamp_release)
    assert (await preview.cost(release))[BANDCAMP].requests == 1
    world.bandcamp.failures["listing:1"] = BandcampError("blocked")
    assert (await preview.cost(account))[BANDCAMP] == Cost(problem=Problem("blocked"))


async def test_a_large_job_is_stretched_by_the_daily_ceiling(world: World) -> None:
    world.jobs.state.settings = {"discogs_daily_ceiling": 400}
    releases = tuple(ListedRelease(n, role="Main") for n in range(100))
    world.discogs.artist_pages[42] = [ListingPage(1, 10, releases=releases)]

    cost = (await world.preview().cost(artist_job(DISCOGS)))[DISCOGS]

    assert cost.requests == 911
    assert cost.seconds == pytest.approx(timedelta(days=2).total_seconds() + 111)


def test_a_spent_quota_says_when_it_ends() -> None:
    refused = QuotaExhaustedError("too many requests", resets_at=NOW)

    assert Problem.of(refused) == Problem("too many requests", ProblemKind.quota, NOW)
