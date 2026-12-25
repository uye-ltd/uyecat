"""Shared SQL batching and transaction-local identity."""

from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from itertools import groupby
from typing import Any

from sqlalchemy import Table, delete, func, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from uyemanager.infra.db.chunks import (
    chunked,
)
from uyemanager.infra.db.identity import (
    IdentityResolver,
)


class SqlWriteBase:
    """Session, clock and the bulk write helpers; knows nothing about any source's identity."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._session = session
        self._clock = clock

    async def _replace_children(
        self,
        model: type[Any],
        owner_column: InstrumentedAttribute[int],
        owner_ids: Sequence[int],
        rows: Sequence[dict[str, Any]],
    ) -> None:
        for owners in chunked(owner_ids):
            await self._session.execute(delete(model).where(owner_column.in_(owners)))
        await self._insert_ignoring_conflicts(model, rows)

    async def _insert_ignoring_conflicts(
        self, model: type[Any], rows: Sequence[dict[str, Any]]
    ) -> None:
        for chunk in chunked(rows):
            await self._session.execute(pg_insert(model).values(chunk).on_conflict_do_nothing())

    async def _upsert(
        self,
        model: type[Any],
        rows: Sequence[dict[str, Any]],
        *,
        sticky: Sequence[str] = (),
    ) -> None:
        """Insert or overwrite; a ``sticky`` boolean column, once true, stays true.

        A row writes only the columns it names, and of several rows with one key the later
        wins, column by column. Rows go out in the order of their key, so two transactions
        that write the same ones wait for each other instead of deadlocking.
        """
        table: Table = model.__table__
        pk_names = {column.name for column in table.primary_key.columns}
        shapes: dict[frozenset[str], list[dict[str, Any]]] = defaultdict(list)
        for row in _merge_by_key(rows, *sorted(pk_names)):
            shapes[frozenset(row)].append(row)
        # Shapes go out one after another, outside that order. Only tracks and their album links
        # have several. `IdentityResolver.update_links` has locked the ids of the tracks in order
        # by then, and a link is only written by who holds its track.
        for group in shapes.values():
            await self._upsert_one_shape(model, group, pk_names, sticky)

    async def _upsert_one_shape(
        self,
        model: type[Any],
        rows: Sequence[dict[str, Any]],
        pk_names: set[str],
        sticky: Sequence[str],
    ) -> None:
        table: Table = model.__table__
        keys = [key for key in rows[0] if key in table.c]
        for chunk in chunked(rows):
            stmt = pg_insert(model).values(chunk)
            updates: dict[str, Any] = {k: stmt.excluded[k] for k in keys if k not in pk_names}
            for k in sticky:
                updates[k] = or_(table.c[k], stmt.excluded[k])
            if "updated_at" in table.c:
                updates["updated_at"] = func.now()
            if not updates:
                await self._session.execute(stmt.on_conflict_do_nothing())
                continue
            await self._session.execute(
                stmt.on_conflict_do_update(index_elements=sorted(pk_names), set_=updates)
            )


class SqlRepositoryBase(SqlWriteBase):
    """Adds the Spotify-side identity resolver to the neutral write helpers."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        identity: IdentityResolver | None = None,
    ) -> None:
        super().__init__(session, clock=clock)
        self._identity = identity or IdentityResolver(session)


def _merge_by_key(rows: Sequence[dict[str, Any]], *key_fields: str) -> list[dict[str, Any]]:
    """One row per key, sorted by it: what writing *rows* one after another would leave."""
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        merged.setdefault(tuple(row[field] for field in key_fields), {}).update(row)
    return [merged[key] for key in sorted(merged)]


def _runs_by_key(
    rows: Sequence[dict[str, Any]], *key_fields: str
) -> Iterator[list[dict[str, Any]]]:
    """Rows merged and sorted by key, cut wherever the set of columns changes.

    One statement writes one set of columns. Cutting, rather than collecting the rows of each
    set, keeps every row in the order of its key, so that two transactions cannot deadlock.
    """
    for _, group in groupby(_merge_by_key(rows, *key_fields), key=frozenset):
        yield list(group)


def _dedupe(rows: Sequence[dict[str, Any]], *key_fields: str) -> list[dict[str, Any]]:
    """Keep the last row per key so a single statement never conflicts with itself."""
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        unique[tuple(row[field] for field in key_fields)] = row
    return list(unique.values())
