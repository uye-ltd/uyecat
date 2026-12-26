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
    EntryIdQuery,
    Limit,
    Own,
    Words,
    Year,
)
from uyemanager.api.v1.schemas.browse import (
    ReleaseDetailOut,
    ReleaseKind,
    ReleasePage,
)
from uyemanager.domain.browse import (
    ReleaseFilter,
    ReleaseSort,
)
from uyemanager.domain.catalog import (
    CatalogSource,
    CreditRole,
    ReleaseType,
)

router = APIRouter(prefix="/releases", tags=["releases"], responses=problem_responses(404))


@router.get("", name="list")
async def find(
    context: Context,
    own: Own,
    *,
    q: Words = None,
    source: CatalogSource | None = None,
    saved: bool | None = None,
    saved_before: bool | None = None,
    type: ReleaseKind | None = None,  # noqa: A002
    year_from: Year = None,
    year_to: Year = None,
    artist_id: EntryIdQuery = None,
    role: CreditRole | None = None,
    label_id: EntryIdQuery = None,
    sort: ReleaseSort = ReleaseSort.name,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> ReleasePage:
    """List release groups. With `artist_id`, `role` tells its own from its appearances.

    `added` and `year` put the latest first, releases without a year last.
    """
    where = ReleaseFilter(
        query=q,
        source=source,
        saved=saved,
        saved_before=saved_before,
        type=ReleaseType(type) if type else None,
        year_from=year_from,
        year_to=year_to,
        artist_id=artist_id,
        role=role,
        label_id=label_id,
        own=own,
    )
    page = await context.catalog.releases(where, sort, cursor=cursor, limit=limit)
    return ReleasePage.model_validate(page)


@router.get("/{group_id}")
async def show(group_id: EntryId, context: Context) -> ReleaseDetailOut:
    """Return a release with its editions, their tracks and why the records are one."""
    return ReleaseDetailOut.model_validate(await context.catalog.release(group_id))
