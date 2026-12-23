"""Shared SQL batching and transaction-local identity."""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from itertools import groupby
from typing import Any

from sqlalchemy import Table, delete, func, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from uyecat.infra.db.chunks import chunked
from uyecat.infra.db.identity import IdentityResolver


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
        if owner_ids:
            await self._session.execute(delete(model).where(owner_column.in_(owner_ids)))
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
        """Insert or overwrite; a ``sticky`` boolean column, once true, stays true."""
        if not rows:
            return
        shapes = {frozenset(row) for row in rows}
        if len(shapes) > 1:
            # Preserve input order when an entity is represented more than once.

            for _, group in groupby(rows, key=frozenset):
                await self._upsert(model, list(group), sticky=sticky)
            return
        table: Table = model.__table__
        keys = [key for key in rows[0] if key in table.c]
        pk_names = {column.name for column in table.primary_key.columns}
        rows = _dedupe(rows, *sorted(pk_names))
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


def _dedupe(rows: Sequence[dict[str, Any]], *key_fields: str) -> list[dict[str, Any]]:
    """Keep the last row per key so a single statement never conflicts with itself."""
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        unique[tuple(row[field] for field in key_fields)] = row
    return list(unique.values())
