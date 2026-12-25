from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.schemas.jobs import (
    EventList,
    JobCreate,
    JobList,
    JobMove,
    JobOut,
    JobRepeat,
)

router = APIRouter(prefix="/jobs", tags=["jobs"], responses=problem_responses(404, 409))

type QueueLimit = Annotated[int, Query(ge=1, le=500)]
type PageLimit = Annotated[int, Query(ge=1, le=200)]
type Offset = Annotated[int, Query(ge=0, le=1_000_000)]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(job: JobCreate, context: Context) -> JobOut:
    """Queue a job."""
    created = await context.manage.create(
        job.to_request(), repeat=job.repeat, estimated_requests=job.estimates()
    )
    return JobOut.of(created)


@router.get("")
async def queue(context: Context, limit: QueueLimit = 200, offset: Offset = 0) -> JobList:
    """List the unfinished jobs in the order of the queue, with the progress of their steps."""
    jobs = await context.manage.queue()
    return JobList.of(jobs[offset : offset + limit], total=len(jobs))


@router.get("/finished")
async def finished(context: Context, limit: PageLimit = 50, offset: Offset = 0) -> JobList:
    """List the jobs that are over, the latest first."""
    jobs, total = await context.manage.finished(limit=limit, offset=offset)
    return JobList.of(jobs, total=total)


@router.get("/repeats")
async def repeats(context: Context, limit: PageLimit = 50, offset: Offset = 0) -> JobList:
    """List the jobs that carry a repeat, the last of each series, the next due first."""
    jobs = await context.manage.repeats()
    return JobList.of(jobs[offset : offset + limit], total=len(jobs))


@router.get("/{job_id}")
async def show(job_id: UUID, context: Context) -> JobOut:
    return JobOut.of(await context.manage.show(job_id))


@router.get("/{job_id}/events")
async def events(
    job_id: UUID,
    context: Context,
    after: Annotated[int, Query(ge=0, le=2**62, description="The last event id seen")] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> EventList:
    """List what happened to a job, in the order it was written."""
    await context.manage.show(job_id)
    return EventList.of(await context.manage.events(job_id, after_id=after, limit=limit))


@router.post("/{job_id}/move")
async def move(job_id: UUID, to: JobMove, context: Context) -> JobList:
    """Put a job before another one, or last, and return the queue."""
    jobs = await context.manage.move(job_id, to.before)
    return JobList.of(jobs[:500], total=len(jobs))


@router.post("/{job_id}/pause")
async def pause(job_id: UUID, context: Context) -> JobOut:
    """Pause a job. A running step stops at its next safe boundary."""
    return JobOut.of(await context.manage.pause(job_id))


@router.post("/{job_id}/continue", name="continue")
async def go_on(job_id: UUID, context: Context) -> JobOut:
    """Continue a paused job."""
    return JobOut.of(await context.manage.go_on(job_id))


@router.post("/{job_id}/cancel")
async def cancel(job_id: UUID, context: Context) -> JobOut:
    """End a job for good."""
    return JobOut.of(await context.manage.cancel(job_id))


@router.post("/{job_id}/run-again", status_code=status.HTTP_201_CREATED, name="run-again")
async def run_again(job_id: UUID, context: Context) -> JobOut:
    """Queue the same request once more, as a new job."""
    return JobOut.of(await context.manage.run_again(job_id))


@router.put("/{job_id}/repeat", name="set-repeat")
async def set_repeat(job_id: UUID, to: JobRepeat, context: Context) -> JobOut:
    """Set or stop the repeat of the series of a job. The answer is the job that carries it."""
    return JobOut.of(await context.manage.repeat(job_id, to.repeat))
