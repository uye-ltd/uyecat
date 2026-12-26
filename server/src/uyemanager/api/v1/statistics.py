from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.statistics import (
    StatisticsOut,
)

router = APIRouter(prefix="/statistics", tags=["statistics"])


@router.get("")
async def show(context: Context) -> StatisticsOut:
    """Return the size of the database, its rows and the last build."""
    stats = await context.catalog.statistics()
    return StatisticsOut.of(stats, await context.builds.show())
