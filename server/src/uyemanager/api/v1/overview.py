from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.status import (
    OverviewOut,
)

router = APIRouter(prefix="/overview", tags=["overview"])


@router.get("")
async def show(context: Context) -> OverviewOut:
    """Return everything to poll in one answer. Ask again after `poll_after_seconds`."""
    return OverviewOut.of(await context.status.overview())
