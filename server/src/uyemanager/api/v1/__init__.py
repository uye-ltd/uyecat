"""Version 1 of the API. Every route here needs a login with the role."""

from fastapi import APIRouter, Depends

from uyemanager.api.dependencies import (
    get_editor,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1 import (
    artists,
    build,
    curation,
    goals,
    jobs,
    labels,
    library,
    matches,
    me,
    notifications,
    overview,
    preview,
    records,
    releases,
    reparse,
    search,
    settings,
    sources,
    spotify,
    statistics,
    tracks,
)

router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(get_editor)],
    responses=problem_responses(401, 403, 422, 500, 503),
)
for module in (
    me,
    goals,
    preview,
    jobs,
    settings,
    notifications,
    build,
    reparse,
    sources,
    overview,
    artists,
    labels,
    releases,
    tracks,
    search,
    library,
    matches,
    curation,
    records,
    statistics,
    spotify,
):
    router.include_router(module.router)
