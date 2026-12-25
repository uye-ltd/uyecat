"""Asks the sources before a job is made. These calls spend requests of their quotas."""

from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.v1.schemas.goals import (
    CandidateList,
    CandidatesQuery,
    CostList,
    JobSpec,
)

router = APIRouter(prefix="/preview", tags=["preview"])


@router.post("/candidates")
async def candidates(query: CandidatesQuery, context: Context) -> CandidateList:
    """Look a name or a link up in each source, for the user to confirm one.

    A source that cannot answer says why in `problem`; the others still answer.
    """
    sources = [source.task_source for source in query.sources]
    found = await context.preview.find(query.goal, sources, query.query)
    return CandidateList.of(found)


@router.post("/cost")
async def cost(spec: JobSpec, context: Context) -> CostList:
    """Price a confirmed request. `null` means that it is not known, never a guess."""
    return CostList.of(await context.preview.cost(spec.to_request()))
