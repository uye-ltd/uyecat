"""Fixtures backed by a real Postgres instance.

By default a throwaway container is started; point ``UYECAT_TEST_DB_URL`` at an
existing database to reuse one instead. All database tests share one xdist worker, so the
container is created once per run.
"""

import os
from collections.abc import AsyncIterator, Iterator
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from testcontainers.community.postgres import PostgresContainer

from uyecat.domain.ports import (
    UnitOfWork,
    UnitOfWorkFactory,
)
from uyemanager.infra.db.bandcamp import models as _bandcamp_models  # noqa: F401
from uyemanager.infra.db.catalog import models as _catalog_models  # noqa: F401
from uyemanager.infra.db.curation import models as _curation_models  # noqa: F401
from uyemanager.infra.db.discogs import models as _discogs_models  # noqa: F401
from uyemanager.infra.db.engine import (
    create_session_factory,
)
from uyemanager.infra.db.jobs import models as _job_models  # noqa: F401
from uyemanager.infra.db.models import (
    Base,
)
from uyemanager.infra.db.repository_set import (
    SqlAlchemyRepositories,
)
from uyemanager.infra.db.uow import (
    SqlAlchemyUnitOfWork,
)
from uyemanager.utils.misc import (
    find_project_root,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

TABLES = ", ".join(table.fullname for table in reversed(Base.metadata.sorted_tables))


@pytest.fixture(scope="session")
def postgres_dsn() -> Iterator[str]:
    external = os.environ.get("UYECAT_TEST_DB_URL")
    if external:
        yield external
        return
    with PostgresContainer(
        os.environ.get("UYECAT_TEST_DB_IMAGE", "postgres:18-alpine")
    ) as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        yield (
            f"postgresql+asyncpg://{container.username}:{container.password}"
            f"@{host}:{port}/{container.dbname}"
        )


@pytest.fixture(scope="session")
def migrated_database(postgres_dsn: str) -> str:
    """Bring the schema to head once for the whole session."""
    config = Config(str(find_project_root() / "alembic.ini"))
    config.set_main_option("script_location", str(find_project_root() / "migrations"))
    config.set_main_option("sqlalchemy.url", postgres_dsn.replace("%", "%%"))
    command.upgrade(config, "head")
    return postgres_dsn


@pytest.fixture
async def engine(migrated_database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database, poolclass=None)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    return create_session_factory(engine)


@pytest.fixture
async def app_dsn(engine: AsyncEngine, migrated_database: str) -> AsyncIterator[str]:
    """Return the address for a role with the rights the application has on the server.

    It reads and writes rows and makes temporary tables. It cannot change or truncate a table.
    """
    role = "uyecat_test_app"
    async with engine.begin() as connection:
        schemas = ", ".join(sorted({table.schema or "" for table in Base.metadata.sorted_tables}))
        for statement in (
            f"CREATE ROLE {role} LOGIN PASSWORD 'test'",
            f"GRANT USAGE ON SCHEMA {schemas}, published TO {role}",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schemas} TO {role}",
            f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA {schemas} TO {role}",
        ):
            await connection.execute(text(statement))
    url = make_url(migrated_database).set(username=role, password="test")
    try:
        yield url.render_as_string(hide_password=False)
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f"DROP OWNED BY {role}"))
            await connection.execute(text(f"DROP ROLE {role}"))


@pytest.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest.fixture
def repository(session: AsyncSession) -> SqlAlchemyRepositories:
    return SqlAlchemyRepositories(session)


@pytest.fixture
def uow_factory(session_factory: async_sessionmaker[AsyncSession]) -> UnitOfWorkFactory:
    def factory(task_id: UUID | None = None) -> UnitOfWork:
        return SqlAlchemyUnitOfWork(session_factory, task_id=task_id)

    return factory
