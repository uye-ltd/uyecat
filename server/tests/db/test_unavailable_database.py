"""A database that cannot be reached, or goes away, is reported in one sentence."""

import socket

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from typer.testing import CliRunner

from uyecat.domain.errors import (
    DatabaseUnavailableError,
)
from uyemanager.cli.app import (
    app,
)
from uyemanager.core.settings import (
    DbSettings,
    get_settings,
)
from uyemanager.infra.db.engine import (
    create_engine,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


@pytest.fixture
def nobody_listening(monkeypatch: pytest.MonkeyPatch) -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    monkeypatch.setenv("UYECAT_DB_URL", f"postgresql+asyncpg://u:hidden@127.0.0.1:{port}/music")
    get_settings.cache_clear()
    return port


@pytest.mark.parametrize("command", [["show", "stats"], ["db", "current"], ["db", "upgrade"]])
def test_a_refused_connection_is_one_message(nobody_listening: int, command: list[str]) -> None:
    try:
        result = CliRunner().invoke(app, command)
    finally:
        get_settings.cache_clear()

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    said = " ".join(result.output.split())
    assert f"cannot connect to the database at 127.0.0.1:{nobody_listening}/music" in said
    assert "Traceback" not in said
    assert "hidden" not in said


async def test_wrong_credentials_are_reported(postgres_dsn: str) -> None:
    url = make_url(postgres_dsn)
    engine = create_engine(
        DbSettings(
            _env_file=None,  # type: ignore[call-arg]
            host=url.host or "",
            port=url.port or 5432,
            user="nobody",
            password=SecretStr("wrong"),
            name=url.database or "",
        )
    )
    try:
        with pytest.raises(DatabaseUnavailableError, match="nobody"):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()


async def test_a_dropped_connection_is_reported_without_the_statement(postgres_dsn: str) -> None:
    engine = create_engine(
        DbSettings(_env_file=None, url=postgres_dsn)  # type: ignore[call-arg]
    )
    try:
        async with engine.connect() as victim, engine.connect() as other:
            pid = (await victim.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            await other.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            with pytest.raises(DatabaseUnavailableError, match="lost the connection") as caught:
                await victim.execute(text("SELECT :secret"), {"secret": "stored content"})
            assert "stored content" not in str(caught.value)
    finally:
        await engine.dispose()


async def test_a_failed_statement_is_reported_without_its_parameters(postgres_dsn: str) -> None:
    """They hold what is stored, and an unexpected error ends up in the log or a traceback."""
    engine = create_engine(
        DbSettings(_env_file=None, url=postgres_dsn)  # type: ignore[call-arg]
    )
    try:
        async with engine.connect() as connection:
            with pytest.raises(DBAPIError, match="division by zero") as caught:
                await connection.execute(
                    text("SELECT 1/0, CAST(:secret AS text)"), {"secret": "stored content"}
                )
        assert "stored content" not in str(caught.value)
        assert "SELECT 1/0" in str(caught.value)
    finally:
        await engine.dispose()
