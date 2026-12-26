"""The worker on a real database, with the rights the application has on the server.

First its slices, in this process and for every goal; then the whole ``uyecat worker`` in a process
of its own, which can be killed.
"""

import asyncio
import json
import os
import signal
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import respx
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tests.conftest import (
    make_settings,
)
from tests.db.sources import (
    ALBUMS,
    ARTIST_ID,
    DISCOGS_RELEASES,
    Reply,
    Sources,
)
from tests.db.test_bandcamp_cli import (
    artist_site,
)
from tests.jobs.fakes import (
    BANDCAMP,
    DISCOGS,
    SPOTIFY,
)
from uyecat.app.scan_library import (
    OWNED_ONLY_SCOPE,
    LibrarySource,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyecat.infra.spotify.user_auth import (
    UserToken,
)
from uyecat_tests.helpers import (
    make_bandcamp_settings,
    make_discogs_settings,
)
from uyemanager.core.container import (
    JobsContext,
    jobs_context,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)
from uyemanager.infra.db.token_store import (
    SqlAlchemyTokenStore,
)
from uyemanager.jobs.goals import (
    GOALS,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    Job,
    JobRequest,
    JobState,
    Subject,
    WaitReason,
)
from uyemanager.worker.slices import (
    SliceWorker,
)
from uyemanager.worker.steps import (
    StepRunner,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

type Factory = async_sessionmaker[AsyncSession]

SPOTIFY_URL = "https://spotify.test"
DISCOGS_URL = "https://discogs.test/discogs"
ARTIST = {
    SPOTIFY: Subject(ARTIST_ID, "Radiohead"),
    DISCOGS: Subject("42", "Burial"),
    BANDCAMP: Subject("https://label.example.com", "Band"),
}
LABEL = {
    SPOTIFY: Subject("XL Recordings", "XL Recordings"),
    DISCOGS: Subject("9", "Hyperdub"),
    BANDCAMP: Subject("https://label.example.com", "Band"),
}
ALL = (SPOTIFY, DISCOGS, BANDCAMP)
IN_SPOTIFY, IN_BANDCAMP = (SPOTIFY,), (BANDCAMP,)
RELEASES = Depth.releases
BATCH = 20  # of albums, stored together
QUICK = {SPOTIFY: {"full_tracks": False}}
REQUESTS = [
    JobRequest(Goal.artist_releases, ALL, "", ARTIST),
    JobRequest(Goal.artist_appearances, ALL, "", ARTIST),
    JobRequest(
        Goal.label_releases,
        ALL,
        "",
        LABEL,
        options={SPOTIFY: {"year_from": 1997, "year_to": 1997}},
    ),
    JobRequest(Goal.followed_artists, IN_SPOTIFY, depth=RELEASES),
    JobRequest(
        Goal.own_playlists, IN_SPOTIFY, "", {SPOTIFY: Subject("igor", "Igor")}, depth=RELEASES
    ),
    JobRequest(Goal.saved_albums, IN_SPOTIFY, depth=RELEASES),
    JobRequest(Goal.saved_tracks, IN_SPOTIFY, depth=RELEASES),
    JobRequest(
        Goal.playlist,
        IN_SPOTIFY,
        "",
        {SPOTIFY: Subject("37i9dQZF1DXcBWIGoYBM5M", "On Repeat")},
        depth=RELEASES,
    ),
    JobRequest(Goal.bandcamp_account, IN_BANDCAMP, "", ARTIST),
    JobRequest(
        Goal.bandcamp_release,
        IN_BANDCAMP,
        "",
        {BANDCAMP: Subject("https://label.example.com/album/five", "Five")},
    ),
]


@pytest.fixture
def settings(app_dsn: str) -> Settings:
    settings = make_settings(
        make_discogs_settings(token="t", base_url=DISCOGS_URL, requests_per_minute=60_000),
        client_id="client",
        client_secret="secret",
        base_url=f"{SPOTIFY_URL}/v1",
        token_url=f"{SPOTIFY_URL}/token",
        requests_per_second=1000,
        allow_undocumented=True,
        allow_deprecated=False,
    )
    return settings.model_copy(
        update={
            "db": DbSettings(_env_file=None, url=app_dsn),  # type: ignore[call-arg]
            "bandcamp": make_bandcamp_settings(requests_per_second=1000),
        }
    )


@pytest.fixture
async def context(session_factory: Factory, settings: Settings) -> AsyncIterator[JobsContext]:
    assert session_factory  # empties the tables
    async with jobs_context(settings) as context:
        await context.manage.change_settings({"slice_requests": 10})
        yield context


@pytest.fixture
async def _login(session_factory: Factory) -> None:
    now = datetime.now(UTC)
    scopes = {scope for source in LibrarySource for scope in source.scopes} | {OWNED_ONLY_SCOPE}
    token = UserToken("client", "a", "r", now + timedelta(hours=1), tuple(scopes), now)
    await SqlAlchemyTokenStore(session_factory).save(token)


@pytest.fixture
def web() -> Iterator[Sources]:
    """Answer the clients of this process."""
    sources = Sources()

    def answer(request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if not host.endswith(".test"):
            sources.requests[f"/bandcamp/{host}{path}"] += 1
            return artist_site(request)
        if request.method == "POST":
            token = {"access_token": "t", "expires_in": 3600, "token_type": "Bearer"}
            return httpx.Response(200, json=token)
        status, body = sources.get(path)
        return httpx.Response(status, json=body)

    with respx.mock(assert_all_called=False) as mock:
        mock.route().mock(side_effect=answer)
        yield sources


async def work_off(context: JobsContext, settings: Settings, job: Job) -> Job:
    """Run every step of a job, slice after slice, as the loops of a worker do."""
    queue = context.work_queue("w")
    slices = SliceWorker(queue, StepRunner(settings))
    for source in job.request.sources:
        for _ in range(30):
            if (lease := await queue.claim(source)) is None:
                break
            await slices.work(lease)
    return await context.manage.show(job.id)


# -- Slices ---------------------------------------------------------------------------------------


@pytest.mark.usefixtures("_login")
@pytest.mark.parametrize("request_", REQUESTS, ids=lambda request: request.goal.value)
async def test_every_goal_is_worked_off_in_slices(
    request_: JobRequest, context: JobsContext, settings: Settings, web: Sources
) -> None:
    job = await work_off(context, settings, await context.manage.create(request_))

    assert [(step.state, step.error) for step in job.steps if not step.state.over] == []
    assert job.state in {JobState.succeeded, JobState.partial}, job
    assert all(step.done == step.total for step in job.steps if step.total is not None)
    # What was counted is what was sent, however many clients sent it.
    sent = {
        SPOTIFY: web.spotify_requests(),
        DISCOGS: sum(n for path, n in web.requests.items() if path.startswith("/discogs/")),
        BANDCAMP: sum(n for path, n in web.requests.items() if path.startswith("/bandcamp/")),
    }
    for source in job.request.sources:
        counted = sum(step.requests for step in job.steps if step.source is source)
        assert counted == sent[source] > 0
        async with context.uow_factory() as uow:
            hours = await uow.usage.by_hour(source, datetime.now(UTC) - timedelta(days=1))
        assert sum(hours.values()) == counted


def test_all_goals_are_covered_above() -> None:
    assert {request.goal for request in REQUESTS} == set(GOALS)


@pytest.mark.usefixtures("web")
@pytest.mark.parametrize(
    ("source", "request_", "changes", "error"),
    [
        (DISCOGS, JobRequest(Goal.artist_releases, (DISCOGS,), "", ARTIST), {}, "token"),
        (SPOTIFY, JobRequest(Goal.saved_albums, IN_SPOTIFY, depth=Depth.listed), {}, "login"),
        (
            SPOTIFY,
            JobRequest(Goal.label_releases, IN_SPOTIFY, "", LABEL),
            {"allow_undocumented": False},
            "UNDOCUMENTED",
        ),
    ],
)
async def test_what_the_user_has_to_mend_is_not_tried_again(
    source: TaskSource,
    request_: JobRequest,
    changes: dict[str, Any],
    error: str,
    context: JobsContext,
    settings: Settings,
) -> None:
    broken = settings.model_copy(
        update={
            "discogs": make_discogs_settings(token=""),
            "api": settings.api.model_copy(update=changes),
        }
    )

    job = await work_off(context, broken, await context.manage.create(request_))

    (step,) = job.steps
    assert (step.source, step.state) == (source, JobState.failed)
    assert error in (step.error or "")


@pytest.mark.parametrize("status", [500, 503])
async def test_a_source_that_is_down_is_asked_again_later(
    status: int, context: JobsContext, settings: Settings, web: Sources
) -> None:
    web.before = lambda _: (status, {})
    impatient = settings.model_copy(
        update={"discogs": settings.discogs.model_copy(update={"max_retries": 0})}
    )
    asked = JobRequest(Goal.artist_releases, (DISCOGS,), "", ARTIST)

    job = await work_off(context, impatient, await context.manage.create(asked))

    (step,) = job.steps
    assert (step.state, step.wait_reason) == (JobState.waiting, WaitReason.retry)
    assert step.requests == web.requests.total() > 0


# -- The process ----------------------------------------------------------------------------------


@pytest.fixture
def server() -> Iterator[tuple[Sources, str]]:
    """Answer the clients of other processes."""
    sources = Sources()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.reply(200, {"access_token": "t", "expires_in": 3600, "token_type": "Bearer"})

        def do_GET(self) -> None:
            self.reply(*sources.get(urlsplit(self.path).path))

        def reply(self, status: int, body: dict[str, Any]) -> None:
            payload = json.dumps(body).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                if status == httpx.codes.TOO_MANY_REQUESTS:
                    self.send_header("Retry-After", "7200")
                self.end_headers()
                self.wfile.write(payload)
            except ConnectionError:
                pass  # the worker was killed while it waited

        def log_message(self, fmt: str, *args: object) -> None:
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        yield sources, f"http://127.0.0.1:{http.server_port}"
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


@pytest.fixture
def environment(app_dsn: str, server: tuple[Sources, str], tmp_path: Path) -> dict[str, str]:
    """Return variables that name only what belongs to the test, for a directory without `.env`."""
    _, url = server
    kept = {k: v for k, v in os.environ.items() if not k.upper().startswith("UYECAT_")}
    return kept | {
        "UYECAT_DB_URL": app_dsn,
        "UYECAT_BASE_URL": f"{url}/v1",
        "UYECAT_TOKEN_URL": f"{url}/token",
        "UYECAT_CLIENT_ID": "client",
        "UYECAT_CLIENT_SECRET": "do-not-log-this",
        "UYECAT_ALLOW_DEPRECATED": "false",
        "UYECAT_REQUESTS_PER_SECOND": "1000",
        "UYECAT_DISCOGS_BASE_URL": f"{url}/discogs",
        "UYECAT_DISCOGS_TOKEN": "do-not-log-this",
        "UYECAT_DISCOGS_REQUESTS_PER_MINUTE": "60000",
        "UYECAT_LOG_DIR": str(tmp_path / "logs"),
        "UYECAT_WORKER_POLL_INTERVAL": "0.05",
        "UYECAT_WORKER_ALIVE_FILE": str(tmp_path / "alive"),
    }


type Start = Callable[[], Awaitable[asyncio.subprocess.Process]]


@pytest.fixture
async def start(
    session_factory: Factory, environment: dict[str, str], tmp_path: Path
) -> AsyncIterator[Start]:
    assert session_factory  # empties the tables
    processes: list[asyncio.subprocess.Process] = []

    async def _start() -> asyncio.subprocess.Process:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "from uyemanager.main import main; main()",
            "worker",
            env=environment,
            cwd=tmp_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        processes.append(process)
        return process

    yield _start
    for process in processes:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def stop(process: asyncio.subprocess.Process) -> str:
    """End a worker as a container does, see that it went well, and return what it wrote."""
    process.send_signal(signal.SIGTERM)
    output, _ = await asyncio.wait_for(process.communicate(), 20)
    assert process.returncode == 0, output.decode()
    assert "do-not-log-this" not in output.decode()
    return output.decode()


async def until(happened: Callable[[], Awaitable[object]]) -> None:
    for _ in range(600):
        if await happened():
            return
        await asyncio.sleep(0.05)
    pytest.fail("it has not happened")


async def column(factory: Factory, sql: str) -> Sequence[Any]:
    async with factory() as session:
        return (await session.scalars(text(sql))).all()


async def execute(engine: AsyncEngine, sql: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql))


async def test_a_scan_goes_on_where_a_killed_worker_left_it(
    server: tuple[Sources, str],
    start: Start,
    context: JobsContext,
    session_factory: Factory,
    engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    sources, _ = server
    killed = Event()

    def only_some(path: str) -> Reply | None:
        albums = sum(1 for asked in sources.requests if asked.startswith("/v1/albums/"))
        if path.startswith("/v1/albums/") and albums > BATCH + 2:
            killed.wait(20)
        return None

    async def stored() -> Sequence[Any]:
        return await column(
            session_factory,
            "SELECT external_id FROM spotify.album_external_ids "
            "JOIN spotify.album_completions USING (album_id)",
        )

    async def finished() -> bool:
        return (await context.manage.show(job.id)).finished_at is not None

    async def waits() -> bool:
        return (await context.manage.show(job.id)).state is JobState.waiting

    sources.before = only_some
    await context.manage.change_settings({"slice_requests": 200})
    asked = JobRequest(Goal.artist_releases, IN_SPOTIFY, "", ARTIST, options=QUICK)
    job = await context.manage.create(asked)
    first = await start()
    await until(stored)
    first.kill()
    await first.wait()
    before = await stored()
    killed.set()
    assert len(before) == BATCH
    sources.requests.clear()
    sources.before = lambda _: None

    async def is_up() -> bool:
        return (tmp_path / "alive").exists()

    # What the killed worker left behind says nothing about the next one.
    (tmp_path / "alive").unlink()
    second = await start()
    # A worker that shows life has taken over the signals that stop it.
    await until(is_up)
    # Nobody takes the step while the lease holds.
    await asyncio.sleep(1)
    assert sources.requests.total() == 0
    await execute(
        engine, "UPDATE ops.job_steps SET heartbeat_at = heartbeat_at - interval '3 minutes'"
    )
    await stop(second)
    third = await start()
    await until(waits)
    await execute(engine, "UPDATE ops.job_steps SET not_before = now()")
    await until(finished)
    await stop(third)

    assert (await context.manage.show(job.id)).state is JobState.succeeded
    assert sorted(await stored()) == sorted(ALBUMS)
    asked_again = {path.rsplit("/", 1)[-1] for path in sources.requests if "/albums/" in path}
    assert asked_again == set(ALBUMS) - set(before)


async def test_a_spent_quota_is_waited_for_also_by_the_next_worker(
    server: tuple[Sources, str], start: Start, context: JobsContext, session_factory: Factory
) -> None:
    sources, _ = server
    sources.before = lambda path: (429, {}) if path.startswith("/v1/") else None

    async def state(job: Job) -> JobState:
        return (await context.manage.show(job.id)).state

    both = await context.manage.create(
        JobRequest(Goal.artist_releases, (SPOTIFY, DISCOGS), "", ARTIST)
    )

    async def waits() -> bool:
        return await state(both) is JobState.waiting

    first = await start()
    await until(waits)
    await stop(first)
    spotify, discogs = (await context.manage.show(both.id)).steps
    assert (spotify.wait_reason, discogs.state) == (WaitReason.quota, JobState.succeeded)
    assert spotify.not_before is not None
    assert spotify.not_before > datetime.now(UTC) + timedelta(hours=1)
    assert await column(session_factory, "SELECT count(*) FROM discogs.releases") == [
        len(DISCOGS_RELEASES)
    ]
    refused = sources.spotify_requests()

    second = await start()
    other = await context.manage.create(JobRequest(Goal.label_releases, (DISCOGS,), "", LABEL))

    async def goes_on() -> bool:
        return await state(other) is JobState.succeeded

    await until(goes_on)
    # A build of an empty catalog may have come before the releases, and the next one waits.
    await context.builds.request()

    async def built() -> bool:
        return (await context.builds.show()).requested_at is None

    await until(built)
    await stop(second)
    assert sources.spotify_requests() == refused
    # The catalog, too, was built with no more than the rights of the application.
    assert (await context.builds.show()).error is None
    assert await column(session_factory, "SELECT count(*) FROM catalog.releases") != [0]


async def test_a_stopped_worker_hands_back_its_step(
    server: tuple[Sources, str], start: Start, context: JobsContext, tmp_path: Path
) -> None:
    sources, _ = server
    asked_for_album = asyncio.Event()
    loop = asyncio.get_running_loop()

    def slowly(path: str) -> Reply | None:
        if path.startswith("/v1/albums/"):
            loop.call_soon_threadsafe(asked_for_album.set)
            time.sleep(0.05)
        return None

    sources.before = slowly
    job = await context.manage.create(
        JobRequest(Goal.artist_releases, IN_SPOTIFY, "", ARTIST, options=QUICK)
    )
    worker = await start()
    await asyncio.wait_for(asked_for_album.wait(), 20)
    assert (tmp_path / "alive").exists()

    output = await stop(worker)

    assert not (tmp_path / "alive").exists()
    assert str(job.id) in output
    (step,) = (await context.manage.show(job.id)).steps
    assert (step.state, step.failures, step.lease_owner) == (JobState.queued, 0, None)
    assert step.requests == sources.spotify_requests()


async def test_a_second_signal_ends_a_worker_that_is_waiting(
    server: tuple[Sources, str], start: Start, context: JobsContext
) -> None:
    sources, _ = server
    over = Event()

    def never(path: str) -> Reply | None:
        if path.startswith("/v1/albums/"):
            over.wait(20)
        return None

    async def waiting() -> bool:
        return any(path.startswith("/v1/albums/") for path in sources.requests)

    sources.before = never
    job = await context.manage.create(JobRequest(Goal.artist_releases, IN_SPOTIFY, "", ARTIST))
    worker = await start()
    await until(waiting)

    worker.send_signal(signal.SIGTERM)
    await asyncio.sleep(0.3)
    assert worker.returncode is None
    worker.send_signal(signal.SIGTERM)

    output, _ = await asyncio.wait_for(worker.communicate(), 5)
    over.set()
    assert worker.returncode == 1, output.decode()
    assert "without waiting" in output.decode()
    (step,) = (await context.manage.show(job.id)).steps
    assert step.state is JobState.running  # until its lease runs out


async def test_the_role_of_these_tests_cannot_change_tables(app_dsn: str) -> None:
    limited = create_async_engine(app_dsn)
    try:
        for forbidden in ("TRUNCATE ops.jobs CASCADE", "CREATE TABLE ops.mine ()"):
            with pytest.raises(ProgrammingError, match="permission denied"):
                await execute(limited, forbidden)
    finally:
        await limited.dispose()
