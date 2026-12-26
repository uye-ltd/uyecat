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
    CollaboratorPage,
    EntryDetailOut,
    EntryPage,
)
from uyemanager.domain.browse import (
    ArtistLibrary,
    Collected,
    EntryFilter,
    EntrySort,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
)
from uyemanager.jobs.models import (
    Goal,
)

router = APIRouter(prefix="/artists", tags=["artists"], responses=problem_responses(404))


@router.get("", name="list")
async def find(
    context: Context,
    own: Own,
    *,
    q: Words = None,
    source: CatalogSource | None = None,
    library: ArtistLibrary | None = None,
    collected: Collected | None = None,
    sort: EntrySort = EntrySort.name,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> EntryPage:
    """List artists. `added` and `releases` put the latest and the most first."""
    where = EntryFilter(q, source, library, collected, own)
    page = await context.catalog.entries(
        CatalogKind.artist, where, sort, cursor=cursor, limit=limit
    )
    return EntryPage.model_validate(page)


@router.get("/{artist_id}")
async def show(artist_id: EntryId, context: Context) -> EntryDetailOut:
    """Return an artist with its source records and what each source has given.

    Its releases are `releases-list` with `artist_id`.
    """
    detail = await context.catalog.entry(CatalogKind.artist, artist_id)
    return EntryDetailOut.of(detail, Goal.artist_releases)


@router.get("/{artist_id}/collaborators")
async def collaborators(
    artist_id: EntryId, context: Context, cursor: Cursor = None, limit: Limit = 50
) -> CollaboratorPage:
    """List who else is credited on its releases and tracks, the most shared first."""
    page = await context.catalog.collaborators(artist_id, cursor=cursor, limit=limit)
    return CollaboratorPage.model_validate(page)
