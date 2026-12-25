from fastapi import APIRouter

from uyemanager.api.v1.schemas.goals import (
    GoalList,
    GoalOut,
)
from uyemanager.jobs.goals import (
    GOALS,
)

router = APIRouter(prefix="/goals", tags=["goals"])


@router.get("", name="list")
async def list_goals() -> GoalList:
    """List what a job can be for, with sources and options. A form is made from it."""
    return GoalList(items=[GoalOut.of(goal, spec) for goal, spec in GOALS.items()])
