from typing import Annotated

from fastapi import APIRouter, Query

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.params import (
    Cursor,
    Limit,
)
from uyemanager.api.v1.schemas.matches import (
    DecidedList,
    DecisionIn,
    DecisionResult,
    MatchSideOut,
    SourceKeyText,
    SuggestionPage,
)
from uyemanager.domain.catalog import (
    CatalogKind,
)

router = APIRouter(prefix="/matches", tags=["matches"], responses=problem_responses(404))


@router.get("")
async def review(
    context: Context, kind: CatalogKind | None = None, cursor: Cursor = None, limit: Limit = 20
) -> SuggestionPage:
    """List the suggestions that wait for a decision, the surest first."""
    return SuggestionPage.of(await context.review.execute(kind, limit, cursor))


@router.get("/side")
async def side(
    context: Context, kind: CatalogKind, key: Annotated[SourceKeyText, Query()]
) -> MatchSideOut:
    """Describe what is known of one side of a suggestion, to tell it from the other."""
    return MatchSideOut.model_validate(await context.catalog.side(kind, key))


@router.get("/decisions")
async def decisions(
    context: Context, kind: CatalogKind | None = None, cursor: Cursor = None, limit: Limit = 50
) -> DecidedList:
    """List the decisions made, the latest first."""
    return DecidedList.of(await context.decisions.execute(kind, limit, cursor))


@router.post("/decisions")
async def decide(decision: DecisionIn, context: Context) -> DecisionResult:
    """Say that two source records are the same, or are not. The next build applies it."""
    report = await context.decide.decide(
        decision.kind, decision.first, decision.second, decision.decision
    )
    return DecisionResult.of(report, await context.builds.show(fresh=True))


@router.delete("/decisions")
async def undecide(
    context: Context,
    kind: CatalogKind,
    first: Annotated[SourceKeyText, Query()],
    second: Annotated[SourceKeyText, Query()],
) -> DecisionResult:
    """Forget a decision."""
    report = await context.decide.undecide(kind, first, second)
    return DecisionResult.of(report, await context.builds.show(fresh=True))
