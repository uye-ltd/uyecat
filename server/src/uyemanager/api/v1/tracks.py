from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.params import (
    Cursor,
    EntryId,
    Limit,
    Own,
    Words,
)
from uyemanager.api.v1.schemas.browse import (
    TrackDetailOut,
    TrackPage,
)

router = APIRouter(prefix="/tracks", tags=["tracks"], responses=problem_responses(404))


@router.get("", name="list")
async def find(
    context: Context, own: Own, q: Words = None, cursor: Cursor = None, limit: Limit = 50
) -> TrackPage:
    """List recordings, the latest added first. `q` looks in title, artists and release."""
    page = await context.catalog.tracks(q, own, cursor=cursor, limit=limit)
    return TrackPage.model_validate(page)


@router.get("/{track_id}")
async def show(track_id: EntryId, context: Context) -> TrackDetailOut:
    """Return a recording with its source tracks and the releases that list it."""
    return TrackDetailOut.model_validate(await context.catalog.track(track_id))
