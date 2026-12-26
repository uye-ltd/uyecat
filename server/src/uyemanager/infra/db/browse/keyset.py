"""Pages by key: the cursor names the last row given, so rows added meanwhile shift nothing.

A cursor is opaque to a client. It holds the order it was made for and the sort values of a row.
"""

import base64
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, literal, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.browse import (
    InvalidCursorError,
)

_BIGINT = 2**63


def encode(order: str, values: Sequence[object]) -> str:
    plain = [value.isoformat() if isinstance(value, datetime) else value for value in values]
    text = json.dumps([order, *plain], separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def decode(cursor: str, order: str, types: Sequence[type]) -> list[Any]:
    """Read the sort values of a cursor made for *order*, of the types given.

    Raises:
        InvalidCursorError: it is something else.
    """
    refusal = InvalidCursorError("this cursor is not one of this list in this order")
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        found = json.loads(raw)
        if not isinstance(found, list) or len(found) != len(types) + 1 or found[0] != order:
            raise refusal
        return [_value(value, wanted) for value, wanted in zip(found[1:], types, strict=True)]
    except (ValueError, TypeError, RecursionError) as exc:
        raise refusal from exc


def _value(value: object, wanted: type) -> object:
    """Check a value, so that nothing the database would choke on gets to it."""
    if wanted is datetime and isinstance(value, str):
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None:
            return moment
    elif wanted is int and type(value) is int and -_BIGINT <= value < _BIGINT:
        return value
    elif wanted is str and isinstance(value, str) and "\x00" not in value:
        value.encode()  # A lone surrogate, which JSON allows, has no UTF-8.
        return value
    raise ValueError(wanted)


async def read_page(
    session: AsyncSession,
    statement: Select[Any],
    *,
    order: str,
    by: Sequence[tuple[ColumnElement[Any], type]],
    descending: bool,
    cursor: str | None,
    limit: int,
) -> tuple[list[Any], str | None]:
    """Return the rows after *cursor* and the cursor of the next page, if there is one.

    *by* are the sort columns, the last of them unique, all in one direction: then an index on
    them finds the place. The rows carry their values as ``sort_0`` and so on.
    """
    columns = [column for column, _ in by]
    if cursor is not None:
        after = decode(cursor, order, [kind for _, kind in by])
        here = tuple_(*columns)
        there = tuple_(
            *(literal(value, column.type) for value, column in zip(after, columns, strict=True))
        )
        statement = statement.where(here < there if descending else here > there)
    statement = (
        statement.add_columns(*(column.label(f"sort_{i}") for i, column in enumerate(columns)))
        .order_by(*(column.desc() if descending else column.asc() for column in columns))
        .limit(limit + 1)
    )
    rows = list((await session.execute(statement)).all())
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    return rows, encode(order, [getattr(rows[-1], f"sort_{i}") for i in range(len(by))])
