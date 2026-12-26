"""Messages to the user in Telegram."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, Field

from uyemanager.jobs.outbox import (
    NotificationsOverview,
)


class NotificationsOut(BaseModel):
    configured: bool = Field(description="Whether an address and a secret of tg-alerter are set")
    pending: int = Field(description="Messages that wait to be sent")
    last_sent_at: datetime | None
    error: str | None = Field(description="Of the last failed attempt, unless one went since")
    error_at: datetime | None

    @classmethod
    def of(cls, overview: NotificationsOverview) -> Self:
        state = overview.state
        return cls(
            configured=overview.configured,
            pending=state.pending,
            last_sent_at=state.last_sent_at,
            error=state.error,
            error_at=state.error_at,
        )
