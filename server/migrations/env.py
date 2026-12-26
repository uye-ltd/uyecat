import asyncio
import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from uyemanager.core.settings import (
    get_settings,
)
from uyemanager.infra.db.bandcamp import models as bandcamp_models  # noqa: F401  (registers tables)
from uyemanager.infra.db.catalog import models as catalog_models  # noqa: F401  (registers tables)
from uyemanager.infra.db.curation import models as curation_models  # noqa: F401  (registers tables)
from uyemanager.infra.db.discogs import models as discogs_models  # noqa: F401  (registers tables)
from uyemanager.infra.db.engine import (
    report_unavailable,
)
from uyemanager.infra.db.jobs import models as job_models  # noqa: F401  (registers tables)
from uyemanager.infra.db.models import (
    Base,
)

config = context.config
# alembic.ini sets up logging for the `alembic` command. Inside the CLI it is already set up, and
# `fileConfig` would replace its handlers and disable its loggers.
if config.config_file_name is not None and not logging.getLogger().handlers:
    fileConfig(config.config_file_name)

# Tests pre-set the URL on the Config object; otherwise it comes from the app settings.
if not config.get_main_option("sqlalchemy.url", None):
    config.set_main_option("sqlalchemy.url", get_settings().db.dsn().replace("%", "%%"))

target_metadata = Base.metadata

# Schemas whose tables this project owns. Later sources add their own name here.
MANAGED_SCHEMAS = frozenset(
    {"spotify", "discogs", "bandcamp", "catalog", "ops", "published", "curation"}
)


COLLATED_INDEXES = frozenset({"ix_artists_folded", "ix_labels_folded", "ix_release_groups_folded"})


def include_name(name: str | None, type_: str, _parent_names: dict[str, str | None]) -> bool:
    """Limit autogenerate to our schemas.

    Alembic reports the default schema (public) as ``None`` and filters on it too, so
    ``None`` is refused: that keeps ``alembic_version`` and ``public.blue_tracks`` out of the
    comparison. Enum types and the view are not tables, so nothing in ``public`` is managed.
    """
    if type_ == "schema":
        return name in MANAGED_SCHEMAS
    # Ordered by an expression with a collation, which reflection loses: every comparison would
    # report them. No model declares them; tests/db/test_migrations.py looks at what they are.
    return not (type_ == "index" and name in COLLATED_INDEXES)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_schemas=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_schemas=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        # PostgreSQL searches a schema named after the user first. For the user "spotify" that is
        # our own schema, which Alembic would then take for the default one and skip.
        connect_args={"server_settings": {"search_path": "public"}},
    )
    report_unavailable(connectable.sync_engine)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
