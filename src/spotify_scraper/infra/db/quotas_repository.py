"""SQL adapter for quotas."""

from sqlalchemy import select

from spotify_scraper.domain.models import (
    RateLimit,
)
from spotify_scraper.infra.db.models import (
    RateLimitRow,
)
from spotify_scraper.infra.db.repository_base import SqlRepositoryBase


class SqlAlchemyQuotaRepository(SqlRepositoryBase):
    async def record_rate_limit(self, limit: RateLimit) -> None:
        """Keep the newest refusal per group; an older one says nothing once it is stale."""
        await self._upsert(
            RateLimitRow,
            [
                {
                    "endpoint_group": limit.endpoint_group,
                    "endpoint": limit.endpoint,
                    "resets_at": limit.resets_at,
                    "observed_at": limit.observed_at,
                }
            ],
        )

    async def rate_limits(self) -> list[RateLimit]:
        stmt = select(RateLimitRow).order_by(RateLimitRow.endpoint_group)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [
            RateLimit(
                endpoint_group=row.endpoint_group,
                endpoint=row.endpoint,
                resets_at=row.resets_at,
                observed_at=row.observed_at,
            )
            for row in rows
        ]
