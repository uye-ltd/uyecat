"""The user's own data: favourites, hidden entries, notes and tags.

``kind`` is ``group`` for a release as a work, and ``entry_id`` the id the catalog has now.
"""

from typing import Annotated

from fastapi import APIRouter, Query

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.params import (
    EntryId,
)
from uyemanager.api.v1.schemas.curation import (
    OwnIn,
    OwnOut,
    SummaryOut,
    TagIn,
    TagText,
)
from uyemanager.domain.curation import (
    CurationKind,
)

router = APIRouter(prefix="/curation", tags=["curation"], responses=problem_responses(404))


@router.get("")
async def summary(context: Context) -> SummaryOut:
    """Return the tags with how many entries have each, and how many are favourite or hidden."""
    return SummaryOut.model_validate(await context.own.summary())


@router.get("/{kind}/{entry_id}")
async def show(kind: CurationKind, entry_id: EntryId, context: Context) -> OwnOut:
    """Return everything of the user's about an entry, the note included."""
    return OwnOut.model_validate(await context.own.show(kind, entry_id))


@router.patch("/{kind}/{entry_id}")
async def change(kind: CurationKind, entry_id: EntryId, own: OwnIn, context: Context) -> OwnOut:
    """Set what is sent: favourite, hidden, or the note; an empty note removes it."""
    return OwnOut.model_validate(await context.own.change(kind, entry_id, own.to_change()))


@router.post("/{kind}/{entry_id}/tags", name="add_tag")
async def add_tag(kind: CurationKind, entry_id: EntryId, body: TagIn, context: Context) -> OwnOut:
    """Tag an entry. Tags compare without case, and keep the spelling they were first given."""
    return OwnOut.model_validate(await context.own.add_tag(kind, entry_id, body.tag))


@router.delete("/{kind}/{entry_id}/tags", name="remove_tag")
async def remove_tag(
    kind: CurationKind,
    entry_id: EntryId,
    context: Context,
    tag: Annotated[TagText, Query()],
) -> OwnOut:
    """Take a tag off an entry."""
    return OwnOut.model_validate(await context.own.remove_tag(kind, entry_id, tag))
