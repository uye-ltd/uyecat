"""What the sources are up to and what needs the user."""

from collections.abc import Sequence
from datetime import datetime, timedelta

import pytest

from tests.jobs.fakes import (
    DISCOGS,
    NOW,
    SPOTIFY,
    Clock,
    FakeCatalogState,
    FakeJobDatabase,
    artist_job,
)
from uyecat.domain.models import (
    RateLimit,
)
from uyemanager.app.build_catalog import (
    RULES_VERSION,
    BuildReason,
)
from uyemanager.domain.catalog import (
    BuildState,
)
from uyemanager.domain.spotify_account import (
    SpotifyAccount,
)
from uyemanager.jobs.build_queue import (
    CatalogBuildsUseCase,
)
from uyemanager.jobs.builds import (
    BuildRecord,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.models import (
    WaitReason,
)
from uyemanager.jobs.status import (
    AttentionKind,
    LoginState,
    StatusUseCase,
    Waiting,
)
from uyemanager.jobs.transitions import (
    Outcome,
    Result,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)

SCOPES = ("user-follow-read", "user-library-read")


class Spotify:
    def __init__(self) -> None:
        self.scopes: Sequence[str] | None = SCOPES
        self.renewal_failed_at: datetime | None = None
        self.limits: list[RateLimit] = []

    async def login(self) -> SpotifyAccount | None:
        if self.scopes is None:
            return None
        return SpotifyAccount(tuple(self.scopes), None, None, self.renewal_failed_at)

    async def rate_limits(self) -> list[RateLimit]:
        return self.limits


@pytest.fixture
def spotify() -> Spotify:
    return Spotify()


@pytest.fixture
def status(
    database: FakeJobDatabase, catalog: FakeCatalogState, clock: Clock, spotify: Spotify
) -> StatusUseCase:
    catalog.now = BuildState(RULES_VERSION, NOW)
    return StatusUseCase(
        database,
        CatalogBuildsUseCase(database, catalog.uows, clock=clock),
        configured={SPOTIFY: True, DISCOGS: False},
        account=spotify.login,
        needed_scopes=SCOPES,
        rate_limits=spotify.rate_limits,
        clock=clock,
    )


async def test_nothing_goes_on(status: StatusUseCase) -> None:
    overview = await status.overview()

    assert not overview.busy
    assert (overview.queue, overview.attention) == ((), ())
    spotify, discogs, bandcamp = overview.sources
    assert spotify.login == LoginState(logged_in=True, missing_scopes=())
    assert (spotify.configured, discogs.configured, bandcamp.configured) == (True, False, False)
    assert (spotify.daily_ceiling, discogs.daily_ceiling, discogs.login) == (3000, None, None)


async def test_the_sources_say_what_runs_waits_and_was_asked(
    status: StatusUseCase,
    manage: ManageJobsUseCase,
    queue: WorkQueue,
    spotify: Spotify,
    database: FakeJobDatabase,
    clock: Clock,
) -> None:
    job = await manage.create(artist_job(SPOTIFY, DISCOGS))
    clock.pass_(minutes=1)
    await manage.create(artist_job(DISCOGS))
    lease = await queue.claim(SPOTIFY)
    assert lease
    until = NOW + timedelta(hours=2)
    await queue.settle(lease, Outcome(Result.quota, "spent", until), done=1, total=4, requests=7)
    running = await queue.claim(DISCOGS)
    assert running
    async with database() as uow:
        await uow.usage.add(SPOTIFY, NOW.replace(minute=0), large=True, requests=5)
        await uow.usage.add(SPOTIFY, NOW - timedelta(days=2), large=False, requests=900)
        await uow.commit()
    spotify.limits = [
        RateLimit("albums", "/albums", until, NOW),
        RateLimit("search", "/search", NOW - timedelta(minutes=1), NOW),
    ]

    states = {state.source: state for state in await status.sources()}

    assert (states[SPOTIFY].requests, states[SPOTIFY].large_requests) == (12, 5)
    assert states[SPOTIFY].waiting == (
        Waiting(WaitReason.quota, until),
        Waiting(WaitReason.quota, until, "albums"),
    )
    assert states[SPOTIFY].running is None
    discogs = states[DISCOGS]
    assert discogs.running
    assert (discogs.running.job_id, discogs.queued, discogs.waiting) == (job.id, 1, ())
    assert (await status.overview()).busy


async def test_what_needs_the_user(
    status: StatusUseCase,
    manage: ManageJobsUseCase,
    queue: WorkQueue,
    spotify: Spotify,
    database: FakeJobDatabase,
    clock: Clock,
) -> None:
    job = await manage.create(artist_job(DISCOGS))
    lease = await queue.claim(DISCOGS)
    assert lease
    await queue.settle(lease, Outcome(Result.failed, "no token"), done=0, total=None, requests=0)
    database.state.build = BuildRecord(error="out of memory", finished_at=NOW)
    spotify.scopes = ("user-follow-read",)

    login, build, failed = (await status.overview()).attention

    assert (login.kind, login.source) == (AttentionKind.login_required, SPOTIFY)
    assert login.message == "the login lacks user-library-read"
    assert (build.kind, build.message) == (AttentionKind.build_failed, "out of memory")
    assert failed.kind is AttentionKind.failed_job
    assert failed.job
    assert (failed.job.id, failed.source, failed.message) == (job.id, DISCOGS, "no token")

    spotify.scopes = None
    clock.pass_(days=8)
    login, build = (await status.overview()).attention
    assert login.message == "not logged in"


async def test_the_due_check_is_not_made_at_every_look(
    database: FakeJobDatabase, catalog: FakeCatalogState, clock: Clock
) -> None:
    builds = CatalogBuildsUseCase(
        database, catalog.uows, clock=clock, status_age=timedelta(seconds=30)
    )
    catalog.now = BuildState(RULES_VERSION, NOW)
    assert not (await builds.show()).due

    catalog.now = BuildState(RULES_VERSION, NOW, frozenset({"discogs"}))
    clock.pass_(seconds=29)
    assert not (await builds.show()).due
    clock.pass_(seconds=1)
    assert (await builds.show()).reasons == (BuildReason.sources,)

    catalog.now = BuildState(RULES_VERSION, clock.now)
    database.state.build = BuildRecord(finished_at=clock.now)
    assert not (await builds.show()).due


async def test_a_refused_renewal_needs_a_new_login(status: StatusUseCase, spotify: Spotify) -> None:
    spotify.renewal_failed_at = NOW

    overview = await status.overview()

    assert [(item.kind, item.message) for item in overview.attention] == [
        (AttentionKind.login_required, "Spotify refused to renew the login")
    ]
