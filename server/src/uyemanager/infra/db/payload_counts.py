"""How many stored responses there are to parse again."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyemanager.infra.db.bandcamp.models import (
    BandcampRawPayloadRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsRawPayloadRow,
)
from uyemanager.infra.db.models import (
    RawPayloadRow,
)


async def count_payloads(session_factory: async_sessionmaker[AsyncSession]) -> int:
    async with session_factory() as session:
        counts = [
            await session.scalar(select(func.count()).select_from(table)) or 0
            for table in (RawPayloadRow, DiscogsRawPayloadRow, BandcampRawPayloadRow)
        ]
    return sum(counts)
