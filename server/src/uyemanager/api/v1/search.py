from typing import Annotated

from fastapi import APIRouter, Query

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.browse import (
    SearchOut,
)

router = APIRouter(prefix="/search", tags=["search"])


@router.get("")
async def find(
    context: Context,
    q: Annotated[str, Query(min_length=1, max_length=200, pattern=r"^[^\x00]*$")],
    limit: Annotated[int, Query(ge=1, le=20, description="Of each kind")] = 5,
) -> SearchOut:
    """Return the best matches of every kind. Lists with `q` give all of them."""
    return SearchOut.model_validate(await context.catalog.search(q, limit=limit))
