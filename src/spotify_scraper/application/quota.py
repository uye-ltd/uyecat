"""What is known about the allowance, and for which part of the API.

Spotify reports no remaining allowance anywhere: the only way to learn about it is to be
refused. So a refusal is worth keeping — a one-shot CLI that forgets it makes the operator
rediscover the same wall on the next run.

The allowance is not one pool. Measured on 2026-09-21 at 00:53 UTC, ``/me/playlists``
answered 429 while ``/search`` and ``/artists/{id}`` served normally, so observations are
filed per endpoint group and one blocked group says nothing about the others.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from spotify_scraper.domain.errors import QuotaExhaustedError
from spotify_scraper.domain.models import RateLimit
from spotify_scraper.domain.ports import UnitOfWorkFactory

# Everything before the first identifier in a path: /me/playlists and /me/tracks share a
# group, /artists/{id} and /artists/{id}/albums share another.
UNKNOWN_GROUP = "unknown"


def endpoint_group(endpoint: str) -> str:
    """Name the part of the API an endpoint belongs to, for filing a refusal under."""
    parts = [part for part in endpoint.split("?", 1)[0].split("/") if part]
    return parts[0] if parts else UNKNOWN_GROUP


@dataclass(frozen=True, slots=True)
class QuotaView:
    """What each endpoint group is known to owe, newest observation per group."""

    limits: tuple[RateLimit, ...]
    now: datetime

    @property
    def blocked(self) -> tuple[RateLimit, ...]:
        return tuple(limit for limit in self.limits if limit.resets_at > self.now)

    def as_dict(self) -> dict[str, object]:
        return {
            limit.endpoint_group: {
                "blocked": limit.resets_at > self.now,
                "resets_at": limit.resets_at.isoformat(),
                "endpoint": limit.endpoint,
            }
            for limit in self.limits
        }


async def remember(uow_factory: UnitOfWorkFactory, exc: QuotaExhaustedError) -> None:
    """File a refusal so the next run can answer "when can I try again" without asking."""
    async with uow_factory() as uow:
        await uow.catalog.record_rate_limit(
            RateLimit(
                endpoint_group=endpoint_group(exc.endpoint),
                endpoint=exc.endpoint,
                resets_at=exc.resets_at,
                observed_at=datetime.now(UTC),
            )
        )
        await uow.commit()
