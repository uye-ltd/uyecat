from typing import Annotated, Literal

from fastapi import APIRouter, Query

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.schemas.browse import (
    LookupOut,
    RawRecordOut,
    RawRecords,
)
from uyemanager.api.v1.schemas.matches import (
    SourceKeyText,
)
from uyemanager.domain.catalog import (
    CatalogKind,
)

router = APIRouter(prefix="/records", tags=["records"], responses=problem_responses(404))

type Key = Annotated[SourceKeyText, Query(description="source:key, as links give it")]


@router.get("")
async def raw(context: Context, kind: CatalogKind, key: Key) -> RawRecords:
    """Return the stored responses of one source record, as JSON."""
    found = await context.catalog.raw(kind, key)
    return RawRecords(key=key, items=[RawRecordOut.model_validate(item) for item in found])


@router.get("/entry")
async def entry(context: Context, kind: Literal["artist", "label", "group"], key: Key) -> LookupOut:
    """Return the id that a source record has now: what a client may keep is the key."""
    asked = CatalogKind(kind)
    return LookupOut(kind=asked, id=await context.catalog.lookup(asked, key))
