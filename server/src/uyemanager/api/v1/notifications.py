from fastapi import APIRouter, status

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.schemas.notifications import (
    NotificationsOut,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
async def show(context: Context) -> NotificationsOut:
    """Return whether messages to Telegram are configured and how they go."""
    return NotificationsOut.of(await context.notifications.show())


@router.post("/test", status_code=status.HTTP_202_ACCEPTED, responses=problem_responses(409))
async def send_test(context: Context) -> NotificationsOut:
    """Ask the worker to send a test message."""
    return NotificationsOut.of(await context.notifications.send_test())
