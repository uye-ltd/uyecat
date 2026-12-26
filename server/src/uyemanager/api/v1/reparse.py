from fastapi import APIRouter, status

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.reparse import (
    ReparseOut,
)

router = APIRouter(prefix="/catalog/reparse", tags=["reparse"])


@router.get("")
async def show(context: Context) -> ReparseOut:
    """Return how parsing the stored responses again goes, or went."""
    return ReparseOut.of(await context.reparse.show())


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def request(context: Context) -> ReparseOut:
    """Ask the worker to parse the stored responses again. It sends no request to any source."""
    return ReparseOut.of(await context.reparse.request())
