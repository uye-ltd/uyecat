from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.status import (
    ScanSettingsChange,
    ScanSettingsOut,
)

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("")
async def show(context: Context) -> ScanSettingsOut:
    """Return the scan settings the worker goes by."""
    return ScanSettingsOut.of(await context.manage.settings())


@router.patch("")
async def change(changes: ScanSettingsChange, context: Context) -> ScanSettingsOut:
    """Change the settings that are sent; `null` lifts a daily ceiling."""
    sent = changes.model_dump(exclude_unset=True)
    return ScanSettingsOut.of(await context.manage.change_settings(sent))
