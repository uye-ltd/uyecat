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
    EntryDetailOut,
    EntryPage,
    LabelArtistPage,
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

router = APIRouter(prefix="/labels", tags=["labels"], responses=problem_responses(404))


@router.get("", name="list")
async def find(
    context: Context,
    own: Own,
    *,
    q: Words = None,
    source: CatalogSource | None = None,
    saved: bool = False,
    collected: Collected | None = None,
    sort: EntrySort = EntrySort.name,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> EntryPage:
    """List labels. `saved` keeps those with a saved album or track.

    Spotify records no walk of a label per entry, so `collected` goes by the other sources.
    """
    library = ArtistLibrary.saved if saved else None
    where = EntryFilter(q, source, library, collected, own)
    page = await context.catalog.entries(CatalogKind.label, where, sort, cursor=cursor, limit=limit)
    return EntryPage.model_validate(page)


@router.get("/{label_id}")
async def show(label_id: EntryId, context: Context) -> EntryDetailOut:
    """Return a label with its source records and what each source has given.

    Its releases are `releases-list` with `label_id`.
    """
    detail = await context.catalog.entry(CatalogKind.label, label_id)
    return EntryDetailOut.of(detail, Goal.label_releases)


@router.get("/{label_id}/artists")
async def artists(
    label_id: EntryId, context: Context, cursor: Cursor = None, limit: Limit = 50
) -> LabelArtistPage:
    """List the artists with releases on the label, the most releases first."""
    page = await context.catalog.label_artists(label_id, cursor=cursor, limit=limit)
    return LabelArtistPage.model_validate(page)
