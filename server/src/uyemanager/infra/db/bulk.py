"""COPY into a table. Millions of rows make INSERT too slow."""

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession


async def copy_records(
    session: AsyncSession,
    table: str,
    columns: Sequence[str],
    records: Iterable[tuple[object, ...]],
    *,
    schema: str | None = None,
) -> None:
    """COPY *records* inside the session's transaction. A streamed result may stay open."""
    raw = await (await session.connection()).get_raw_connection()
    driver: Any = raw.driver_connection
    await driver.copy_records_to_table(
        table, schema_name=schema, columns=list(columns), records=records
    )
