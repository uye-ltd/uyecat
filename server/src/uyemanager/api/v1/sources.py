from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.status import (
    SourceList,
    SourceOut,
)

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", name="list")
async def list_sources(context: Context) -> SourceList:
    """Say of each source whether it is set up, what it was asked for and what it waits for.

    Spotify does not tell how much it allows, so no total is given.
    """
    states = await context.status.sources()
    return SourceList(items=[SourceOut.of(state) for state in states])
