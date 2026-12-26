"""Carrying logins, match decisions, scan settings and the user's own data across ``db reset``.

A reset drops every schema of ours, and these tables hold what no source can give back. So they
are first copied, and committed, to a schema of their own that no migration knows about. It is
dropped in the transaction that puts the rows back. Whatever breaks in between, a failed
migration or a killed process, the copy stays in the database, and the next reset finds it.
"""

from typing import Any

from sqlalchemy import Column, Connection, MetaData, Table, func, inspect, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.schema import CreateTable

from uyemanager.domain.ports import (
    Kept,
)
from uyemanager.infra.db.catalog.models import (
    CatalogMatchDecisionRow,
)
from uyemanager.infra.db.curation.models import (
    CurationMarkRow,
    CurationTagRow,
)
from uyemanager.infra.db.jobs.models import (
    SettingRow,
)
from uyemanager.infra.db.models import (
    Base,
    OAuthTokenRow,
)

STASH_SCHEMA = "db_reset_stash"


def _table(model: type[Base]) -> Table:
    table = model.__table__
    assert isinstance(table, Table)
    return table


_TOKENS = _table(OAuthTokenRow)
_DECISIONS = _table(CatalogMatchDecisionRow)
_SETTINGS = _table(SettingRow)
_MARKS = _table(CurationMarkRow)
_TAGS = _table(CurationTagRow)
_STASH = {
    table: table.to_metadata(MetaData(), schema=STASH_SCHEMA)
    for table in (_TOKENS, _DECISIONS, _SETTINGS, _MARKS, _TAGS)
}
# Where the tables are in a database at an older revision. The others have never moved.
_FORMER = {_TOKENS: _TOKENS.to_metadata(MetaData(), schema="public")}


def _exists(connection: Connection, table: Table) -> bool:
    return inspect(connection).has_table(table.name, schema=table.schema)


def _present(connection: Connection, live: Table) -> Table | None:
    places = (live, _FORMER.get(live))
    return next((t for t in places if t is not None and _exists(connection, t)), None)


def _columns(connection: Connection, table: Table) -> list[Column[Any]]:
    """Return those of *table*; a database at an older revision lacks the newer ones."""
    found = inspect(connection).get_columns(table.name, schema=table.schema)
    names = {column["name"] for column in found}
    return [column for column in table.columns if column.name in names]


def _stash(connection: Connection) -> None:
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {STASH_SCHEMA}"))
    for live, stash in _STASH.items():
        connection.execute(CreateTable(stash, if_not_exists=True))
        present = _present(connection, live)
        if present is None:
            continue
        columns = _columns(connection, present)
        # The copy may hold rows of a reset that failed; what is live now is newer.
        statement = insert(stash).from_select([c.name for c in columns], select(*columns))
        connection.execute(
            statement.on_conflict_do_update(
                index_elements=list(stash.primary_key.columns),
                set_={c.name: statement.excluded[c.name] for c in stash.c if not c.primary_key},
            )
        )


def _restore(connection: Connection) -> Kept:
    kept: dict[Table, int] = {}
    for live, stash in _STASH.items():
        if not _exists(connection, stash):
            continue
        kept[live] = connection.execute(select(func.count()).select_from(stash)).scalar_one()
        present = _present(connection, live)
        if present is None:
            if kept[live]:
                raise LookupError(f"{live.fullname} does not exist, so its rows stay in the stash")
            continue
        names = [c.name for c in _columns(connection, present)]
        connection.execute(
            insert(present)
            .from_select(names, select(*(stash.columns[name] for name in names)))
            .on_conflict_do_nothing()
        )
    connection.execute(text(f"DROP SCHEMA IF EXISTS {STASH_SCHEMA} CASCADE"))
    return Kept(
        logins=kept.get(_TOKENS, 0),
        decisions=kept.get(_DECISIONS, 0),
        settings=kept.get(_SETTINGS, 0),
        own=kept.get(_MARKS, 0) + kept.get(_TAGS, 0),
    )


class SqlAlchemyResetStash:
    """Each call is one transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def stash(self) -> None:
        async with self._session_factory() as session, session.begin():
            await (await session.connection()).run_sync(_stash)

    async def restore(self) -> Kept:
        async with self._session_factory() as session, session.begin():
            return await (await session.connection()).run_sync(_restore)
