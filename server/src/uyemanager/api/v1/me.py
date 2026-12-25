from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Editor,
)
from uyemanager.api.v1.schemas.common import (
    Me,
)

router = APIRouter(prefix="/me", tags=["me"])


@router.get("")
async def profile(editor: Editor) -> Me:
    """Return the username and roles of the caller."""
    return Me(username=editor.username, roles=sorted(editor.roles))
