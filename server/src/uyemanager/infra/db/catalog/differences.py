"""Bringing a catalog table to a wanted state by writing only the rows that differ.

The wanted state is prepared in a temporary table, ``next_<table>``. Readers of the table itself
never wait, and see the previous state until the commit.

Two ways, by what a unique constraint and a foreign key allow:

- ``upsert`` and ``delete_missing`` for a table others refer to: a row that changes stays in place,
  since deleting it would cascade. Parents are upserted before their children are written, and what
  is missing is deleted after.
- ``replace_rows`` for a table nobody refers to: a row that is not wanted exactly as it is goes
  first, then come the new ones. So values under a second unique constraint can move between rows.
"""

from collections.abc import Collection, Mapping, Sequence
from typing import Any

import structlog
from sqlalchemy import (
    ColumnElement,
    Table,
    TableClause,
    and_,
    column,
    delete,
    exists,
    func,
    or_,
    select,
    table,
    text,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.infra.db.models import (
    Base,
)

log = structlog.get_logger(__name__)

# From here on statistics are worth their time at once; fewer changes are left to autovacuum.
_MANY_ROWS = 50_000


def table_of(model: type[Base]) -> Table:
    found = model.__table__
    assert isinstance(found, Table)
    return found


def next_name(model: type[Base]) -> str:
    return f"next_{model.__tablename__}"


def columns_of(model: type[Base]) -> list[str]:
    """List what a build decides on, so not a generated id."""
    return [c.name for c in table_of(model).c if c.identity is None]


class DifferenceWriter:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_next(self, model: type[Base]) -> None:
        columns = ", ".join(columns_of(model))
        await self._session.execute(
            text(
                f"CREATE TEMPORARY TABLE {next_name(model)} ON COMMIT DROP AS"  # noqa: S608
                f" SELECT {columns} FROM {table_of(model).fullname} WITH NO DATA"
            )
        )

    async def upsert(self, model: type[Base], *, kept: Collection[str] = ()) -> int:
        """Insert the rows that are new and update those that differ; return how many.

        In the columns *kept*, NULL among the wanted values means "as it is stored".

        The comparison is in the query and not in ``DO UPDATE ... WHERE``, which would lock,
        and so rewrite in part, every row that stays as it is.
        """
        target, wanted = table_of(model), _next(model)
        keys = [c.name for c in target.primary_key]
        rest = [c.name for c in target.c if c.name not in keys]
        values = [
            func.coalesce(c, target.c[c.name]).label(c.name) if c.name in kept else c
            for c in wanted.c
        ]
        changed = (
            select(*values)
            .outerjoin(target, and_(*(target.c[name] == wanted.c[name] for name in keys)))
            .where(
                or_(
                    target.c[keys[0]].is_(None),
                    *(
                        and_(wanted.c[name].is_not(None), target.c[name] != wanted.c[name])
                        if name in kept
                        else target.c[name].is_distinct_from(wanted.c[name])
                        for name in rest
                    ),
                )
            )
        )
        statement = insert(target).from_select([c.name for c in wanted.c], changed)
        statement = statement.on_conflict_do_update(
            index_elements=keys, set_={name: statement.excluded[name] for name in rest}
        )
        return _count(await self._session.execute(statement))

    async def delete_missing(self, model: type[Base]) -> int:
        """Delete the rows that are not wanted. Comes after ``upsert``, so counting tells if any."""
        target, wanted = table_of(model), _next(model)
        counts = select(
            select(func.count()).select_from(target).scalar_subquery(),
            select(func.count()).select_from(wanted).scalar_subquery(),
        )
        stored, needed = (await self._session.execute(counts)).one()
        if stored == needed:
            return 0
        kept = exists().where(*(wanted.c[c.name] == c for c in target.primary_key))
        return _count(await self._session.execute(delete(target).where(~kept)))

    async def replace_rows(self, model: type[Base], match_on: Sequence[str]) -> tuple[int, int]:
        """Delete the rows not wanted as they are, insert those missing; return both counts.

        *match_on* names columns without NULLs that nearly tell the rows apart, for a hash join.
        """
        target, wanted = table_of(model), _next(model)
        same = _same(target, wanted, columns_of(model), match_on)
        deleted = await self._session.execute(delete(target).where(~exists().where(same)))
        missing = select(wanted).where(~exists().where(same).correlate(wanted))
        names = [c.name for c in wanted.c]
        inserted = await self._session.execute(insert(target).from_select(names, missing))
        return _count(inserted), _count(deleted)

    async def owns(self, model: type[Base]) -> bool:
        """Whether the role is the owner, who alone may maintain a table."""
        return bool(
            await self._session.scalar(
                text(
                    "SELECT pg_has_role(relowner, 'USAGE') FROM pg_class"
                    " WHERE oid = CAST(:name AS regclass)"
                ),
                {"name": table_of(model).fullname},
            )
        )

    async def finish(
        self, written: Mapping[type[Base], int], deleted: Mapping[type[Base], int]
    ) -> None:
        """Log what was written, and refresh the statistics of what has changed a lot."""
        log.info(
            "catalog rows written",
            written={model.__tablename__: count for model, count in written.items() if count},
            deleted={model.__tablename__: count for model, count in deleted.items() if count},
        )
        for model, count in written.items():
            if count + deleted.get(model, 0) >= _MANY_ROWS and await self.owns(model):
                await self._session.execute(text(f"ANALYZE {table_of(model).fullname}"))


def _next(model: type[Base]) -> TableClause:
    return table(next_name(model), *(column(name) for name in columns_of(model)))


def _same(
    target: Table, wanted: TableClause, columns: Sequence[str], match_on: Sequence[str]
) -> ColumnElement[bool]:
    return and_(
        *(
            target.c[name] == wanted.c[name]
            if name in match_on
            else target.c[name].is_not_distinct_from(wanted.c[name])
            for name in columns
        )
    )


def _count(result: Any) -> int:  # noqa: ANN401
    return int(getattr(result, "rowcount", 0))
