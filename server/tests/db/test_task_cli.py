"""`task list|show|resume` for every source, against a real database and with no credentials."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterator, MutableMapping
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import structlog
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

from tests.app.fakes_bandcamp import (
    ACCOUNT_URL,
    FakeBandcamp,
)
from tests.app.fakes_discogs import (
    FakeDiscogsGateway,
)
from tests.conftest import (
    make_settings,
)
from tests.db import (
    test_scrape_bandcamp as bandcamp_case,
)
from tests.db import (
    test_scrape_discogs as discogs_case,
)
from tests.db.test_bandcamp_cli import (
    _reset,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
)
from uyecat.domain.errors import (
    ScraperError,
)
from uyecat.domain.models import (
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyecat.infra.discogs.gateway import (
    DiscogsPayloadReader,
)
from uyecat_tests.factories import (
    make_task,
)
from uyecat_tests.helpers import (
    make_discogs_settings,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.container import (
    BandcampContext,
    DiscogsContext,
)
from uyemanager.core.container import (
    discogs_context as real_discogs_context,
)
from uyemanager.core.settings import (
    DbSettings,
    Settings,
)
from uyemanager.infra.db.bandcamp.uow import (
    SqlAlchemyBandcampUnitOfWork,
)
from uyemanager.infra.db.discogs.uow import (
    SqlAlchemyDiscogsUnitOfWork,
)
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

TOKEN = "discogs-token-that-must-stay-secret"
Cli = Callable[..., Any]


@pytest.fixture
def gateway() -> FakeDiscogsGateway:
    return discogs_case.build_gateway()


@pytest.fixture
def world() -> FakeBandcamp:
    return bandcamp_case.build_world()


@pytest.fixture(autouse=True)
def database(
    migrated_database: str,
    monkeypatch: pytest.MonkeyPatch,
    gateway: FakeDiscogsGateway,
    world: FakeBandcamp,
) -> str:
    """Real contexts for the database, fakes for the two sources, and no way out of here."""
    asyncio.run(_reset(migrated_database))
    base = make_settings(discogs=make_discogs_settings(token=TOKEN))
    assert not base.api.has_credentials
    settings = Settings(
        api=base.api,
        db=DbSettings(_env_file=None, url=migrated_database),  # type: ignore[call-arg]
        scrape=base.scrape,
        discogs=base.discogs,
        bandcamp=base.bandcamp,
    )

    @asynccontextmanager
    async def discogs_context(
        settings: Settings,
        *,
        limits: RunLimits = NO_LIMITS,
        needs_token: bool = True,  # noqa: ARG001
    ) -> AsyncIterator[DiscogsContext]:
        engine = create_async_engine(migrated_database)
        factory = create_session_factory(engine)
        yield DiscogsContext(
            settings=settings,
            gateway=gateway,
            decoder=DiscogsPayloadReader(),
            uow_factory=lambda task_id=None: SqlAlchemyDiscogsUnitOfWork(factory, task_id=task_id),
            stop=StopController(limits, meter=discogs_case.RunMeter(gateway)),
        )
        await engine.dispose()

    @asynccontextmanager
    async def bandcamp_context(
        settings: Settings, *, limits: RunLimits = NO_LIMITS
    ) -> AsyncIterator[BandcampContext]:
        engine = create_async_engine(migrated_database)
        factory = create_session_factory(engine)
        yield BandcampContext(
            settings=settings,
            fetcher=world,
            parser=world,
            uow_factory=lambda task_id=None: SqlAlchemyBandcampUnitOfWork(factory, task_id=task_id),
            stop=StopController(limits, meter=bandcamp_case.RunMeter(world)),
        )
        await engine.dispose()

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a command tried to send an HTTP request")

    monkeypatch.setattr("uyemanager.cli.runner.get_settings", lambda: settings)
    monkeypatch.setattr("uyemanager.cli.runner.discogs_context", discogs_context)
    monkeypatch.setattr("uyemanager.cli.runner.bandcamp_context", bandcamp_context)
    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    return migrated_database


@pytest.fixture(autouse=True)
def logs() -> Iterator[list[MutableMapping[str, Any]]]:
    """Keep log lines out of the JSON on stdout: tests never call `setup_logging`."""
    with structlog.testing.capture_logs() as captured:
        yield captured


@pytest.fixture
def cli() -> Cli:
    def run(*args: str, code: int = 0) -> Any:  # noqa: ANN401
        result = CliRunner().invoke(app, ["--output-format", "json", *args])
        assert result.exit_code == code, result.output
        return json.loads(result.output) if code == 0 else " ".join(result.output.split())

    return run


def test_a_stopped_discogs_run_is_listed_shown_and_resumed_as_one_task(
    cli: Cli, gateway: FakeDiscogsGateway
) -> None:
    started = cli("discogs", "artist", "1", "--force", "--max-requests", "4")
    assert started["status"] == "partial"
    (listed,) = cli("task", "list", "--source", "discogs")["tasks"]
    assert listed["id"] == started["task_id"]
    assert (listed["source"], listed["kind"], listed["target"]) == (
        "discogs",
        "artist_catalog",
        "1",
    )
    spent = gateway.request_count

    resumed = cli("task", "resume", started["task_id"])

    assert resumed["status"] == "succeeded"
    assert resumed["task_id"] == started["task_id"]
    assert resumed["requests"] == gateway.request_count - spent
    # The listing that --force restarted was not restarted again.
    assert gateway.count("artist_page:1:1") == 1
    page = cli("task", "list")
    assert page["total"] == 1
    assert page["tasks"][0]["counters"]["requests"] == gateway.request_count
    shown = cli("task", "show", started["task_id"])
    assert shown["entity_counts"] == {"artist": 1, "master": 2, "release": 5}
    assert "already succeeded" in cli("task", "resume", started["task_id"], code=1)


def test_without_a_token_no_discogs_task_is_created_or_reopened(
    cli: Cli, database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = asyncio.run(
        _save(
            database,
            source=TaskSource.discogs,
            kind=TaskKind.label,
            target="7",
            status=TaskStatus.partial,
            params={},
        )
    )
    before = cli("task", "show", str(task_id))
    base = make_settings()
    settings = Settings(
        api=base.api,
        db=DbSettings(_env_file=None, url=database),  # type: ignore[call-arg]
        scrape=base.scrape,
        discogs=base.discogs,
        bandcamp=base.bandcamp,
    )
    monkeypatch.setattr("uyemanager.cli.runner.get_settings", lambda: settings)
    monkeypatch.setattr("uyemanager.cli.runner.discogs_context", real_discogs_context)

    for command in (["discogs", "artist", "1"], ["task", "resume", str(task_id)]):
        assert "UYECAT_DISCOGS_TOKEN" in cli(*command, code=1)

    assert cli("task", "list")["total"] == 1
    assert cli("task", "show", str(task_id)) == before


def test_task_output_for_discogs_holds_no_content_and_no_token(
    cli: Cli, gateway: FakeDiscogsGateway, logs: list[MutableMapping[str, Any]]
) -> None:
    gateway.failures["release:22"] = ScraperError("boom")
    task_id = json.loads(
        CliRunner().invoke(app, ["--output-format", "json", "discogs", "artist", "1"]).output
    )["task_id"]

    for args in (["task", "list"], ["task", "show", task_id], ["show", "stats"]):
        for flags in ([], ["--output-format", "json"]):
            result = CliRunner().invoke(app, [*flags, *args])
            assert result.exit_code == 0, result.output
            for hidden in ("Band", "Release ", "Master twelve", TOKEN):
                assert hidden not in result.output
    error = cli("task", "show", task_id)["task"]["error"]
    assert error == "releases not fetched: 1; the next run tries them again"
    assert logs
    assert TOKEN not in str(logs)


def test_a_bandcamp_account_resumes_in_its_own_task(cli: Cli, world: FakeBandcamp) -> None:
    started = cli("bandcamp", "account", ACCOUNT_URL, "--max-requests", "2")

    resumed = cli("task", "resume", started["task_id"])

    assert (resumed["status"], resumed["task_id"]) == ("succeeded", started["task_id"])
    assert world.request_count == bandcamp_case.TOTAL_REQUESTS
    assert cli("task", "list", "--source", "bandcamp")["total"] == 1
    assert cli("task", "list", "--source", "discogs")["total"] == 0
    assert cli("task", "show", started["task_id"])["entity_counts"] == {
        "account": 2,
        "album": 4,
        "track": 1,
    }


def test_a_failed_bandcamp_release_resumes(cli: Cli, world: FakeBandcamp) -> None:
    world.failures["release:album:5"] = ScraperError("boom")
    cli("bandcamp", "release", f"{ACCOUNT_URL}/album/5", code=1)
    (task,) = cli("task", "list", "--status", "failed")["tasks"]
    world.failures.clear()

    text = CliRunner().invoke(app, ["task", "resume", task["id"]])

    assert text.exit_code == 0, text.output
    assert "bandcamp release album 5" in text.output
    assert cli("task", "show", task["id"])["task"]["status"] == "succeeded"


def test_a_catalog_build_is_recorded_and_rerun_rather_than_resumed(cli: Cli) -> None:
    built = cli("catalog", "build")
    assert cli("task", "show", built["task_id"])["entity_counts"] == {}
    (task,) = cli("task", "list", "--kind", "catalog_build")["tasks"]
    assert (task["id"], task["source"], task["status"]) == (
        built["task_id"],
        "catalog",
        "succeeded",
    )

    assert "run `catalog build`" in cli("task", "resume", built["task_id"], code=1)


async def _save(dsn: str, **fields: Any) -> UUID:  # noqa: ANN401
    task = make_task(id=uuid4(), **fields)
    engine = create_async_engine(dsn)
    async with create_session_factory(engine)() as session:
        await SqlAlchemyRepositories(session).tasks.save_task(task)
        await session.commit()
    await engine.dispose()
    return task.id


def test_a_running_discogs_task_needs_force_and_a_broken_one_is_refused(
    cli: Cli, database: str
) -> None:
    discogs = {"source": TaskSource.discogs, "kind": TaskKind.label, "params": {}}
    running = asyncio.run(_save(database, target="7", **discogs))
    broken = asyncio.run(_save(database, target="x", status=TaskStatus.failed, **discogs))

    assert "--force" in cli("task", "resume", str(running), code=1)
    assert "invalid parameters" in cli("task", "resume", str(broken), code=1)
    assert cli("task", "resume", str(running), "--force")["status"] == "succeeded"
    assert cli("task", "list")["total"] == 2
