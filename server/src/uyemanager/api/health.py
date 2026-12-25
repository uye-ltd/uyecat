from fastapi import APIRouter, Response
from pydantic import BaseModel

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)

router = APIRouter(tags=["health"], responses=problem_responses(500))


class Liveness(BaseModel):
    status: str = "ok"


class Readiness(BaseModel):
    status: str
    database: str


@router.get("/live")
async def live() -> Liveness:
    """Report that the HTTP process is alive."""
    return Liveness()


@router.get("/ready")
async def ready(context: Context, response: Response) -> Readiness:
    """Report readiness; 503 only when the database does not answer."""
    status = "ok" if await context.database_answers() else "unavailable"
    if status != "ok":
        response.status_code = 503
    return Readiness(status=status, database=status)
