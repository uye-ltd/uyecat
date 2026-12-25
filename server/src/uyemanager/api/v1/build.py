from fastapi import APIRouter, status

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.status import (
    BuildOut,
)

router = APIRouter(prefix="/catalog/build", tags=["build"])


@router.get("")
async def show(context: Context) -> BuildOut:
    """Return when the catalog was built, why it is behind, and how builds go."""
    return BuildOut.of(await context.builds.show())


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def request(context: Context) -> BuildOut:
    """Ask the worker to build the catalog now."""
    return BuildOut.of(await context.builds.request())
