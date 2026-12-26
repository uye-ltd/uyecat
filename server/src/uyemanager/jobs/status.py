"""What goes on: the sources, the queue and what needs the user. Read often, so in few queries.

Spotify does not say how much it allows. What is known of a source is what it was asked for in the
last day, the ceiling the user has set for large jobs, and until when it has refused.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from uyecat.domain.models import (
    RateLimit,
    TaskSource,
)
from uyemanager.domain.spotify_account import (
    SpotifyAccount,
)
from uyemanager.jobs.build_queue import (
    BuildOverview,
    CatalogBuildsUseCase,
)
from uyemanager.jobs.models import (
    Job,
    JobState,
    JobStep,
    WaitReason,
)
from uyemanager.jobs.ports import (
    JobUnitOfWorkFactory,
)
from uyemanager.jobs.settings import (
    ScanSettings,
    read_settings,
)
from uyemanager.jobs.usage import (
    window_start,
)

# The catalog is built from what the sources have; it is not one that is asked.
ASKED: Final = (TaskSource.spotify, TaskSource.discogs, TaskSource.bandcamp)
# A failed job asks for attention this long; nothing marks it as seen.
FAILURES_SHOWN: Final = timedelta(days=7)
MOST_FAILURES: Final = 10


@dataclass(frozen=True, slots=True)
class LoginState:
    logged_in: bool
    # Of those the goals need; all of them when there is no login.
    missing_scopes: tuple[str, ...]
    # Spotify refused to renew it: only a new login helps.
    renewal_failed: bool = False


@dataclass(frozen=True, slots=True)
class Waiting:
    reason: WaitReason
    until: datetime
    # The group of endpoints a recorded refusal was about.
    endpoint: str = ""


@dataclass(frozen=True, slots=True)
class Running:
    job_id: UUID
    step: JobStep


@dataclass(frozen=True, slots=True)
class SourceState:
    source: TaskSource
    configured: bool
    # Only of a source that is logged in to as a user.
    login: LoginState | None
    requests: int
    large_requests: int
    daily_ceiling: int | None
    waiting: tuple[Waiting, ...]
    running: Running | None
    queued: int
    # Environment variables that are still to be set.
    missing_variables: tuple[str, ...] = ()


class AttentionKind(StrEnum):
    failed_job = "failed_job"
    login_required = "login_required"
    build_failed = "build_failed"


@dataclass(frozen=True, slots=True)
class Attention:
    kind: AttentionKind
    message: str
    source: TaskSource | None = None
    job: Job | None = None


@dataclass(frozen=True, slots=True)
class Overview:
    at: datetime
    queue: tuple[Job, ...]
    sources: tuple[SourceState, ...]
    build: BuildOverview
    attention: tuple[Attention, ...]

    @property
    def busy(self) -> bool:
        """Whether something is under way, so that it is worth looking again soon."""
        moving = (JobState.running, JobState.queued)
        return (
            any(job.state in moving for job in self.queue)
            or self.build.running_since is not None
            or self.build.requested_at is not None
        )


class StatusUseCase:
    """*account* returns the stored login, or nothing when there is none."""

    def __init__(
        self,
        uow_factory: JobUnitOfWorkFactory,
        builds: CatalogBuildsUseCase,
        *,
        configured: Mapping[TaskSource, bool],
        account: Callable[[], Awaitable[SpotifyAccount | None]],
        needed_scopes: Sequence[str],
        rate_limits: Callable[[], Awaitable[Sequence[RateLimit]]],
        missing_variables: Mapping[TaskSource, Sequence[str]] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._builds = builds
        self._configured = configured
        self._account = account
        self._missing_variables = missing_variables or {}
        self._needed_scopes = tuple(sorted(set(needed_scopes)))
        self._rate_limits = rate_limits
        self._clock = clock

    async def sources(self) -> tuple[SourceState, ...]:
        now = self._clock()
        async with self._uow_factory() as uow:
            queue = await uow.jobs.unfinished()
            settings = read_settings(await uow.settings.read())
            usage = await uow.usage.totals(window_start(now))
        return await self._sources(queue, settings, usage, now)

    async def overview(self) -> Overview:
        now = self._clock()
        async with self._uow_factory() as uow:
            queue = await uow.jobs.unfinished()
            settings = read_settings(await uow.settings.read())
            usage = await uow.usage.totals(window_start(now))
            failed = await uow.jobs.failed(now - FAILURES_SHOWN, limit=MOST_FAILURES)
        sources = await self._sources(queue, settings, usage, now)
        build = await self._builds.show()
        attention = _attention(sources, failed, build)
        return Overview(now, tuple(queue), sources, build, attention)

    async def _sources(
        self,
        queue: Sequence[Job],
        settings: ScanSettings,
        usage: Mapping[tuple[TaskSource, bool], int],
        now: datetime,
    ) -> tuple[SourceState, ...]:
        refusals = [limit for limit in await self._rate_limits() if limit.resets_at > now]
        login = await self._login()
        states = []
        for source in ASKED:
            spotify = source is TaskSource.spotify
            steps = [
                (job.id, step)
                for job in queue
                for step in job.steps
                if step.source is source and not step.state.over
            ]
            running = next(
                (Running(job_id, step) for job_id, step in steps if step.state is JobState.running),
                None,
            )
            states.append(
                SourceState(
                    source,
                    configured=self._configured.get(source, False),
                    login=login if spotify else None,
                    requests=usage.get((source, False), 0) + usage.get((source, True), 0),
                    large_requests=usage.get((source, True), 0),
                    daily_ceiling=settings.daily_ceiling(source),
                    waiting=_waiting([step for _, step in steps], refusals if spotify else [], now),
                    running=running,
                    queued=sum(step.state is JobState.queued for _, step in steps),
                    missing_variables=tuple(self._missing_variables.get(source, ())),
                )
            )
        return tuple(states)

    async def _login(self) -> LoginState:
        account = await self._account()
        granted = account.scopes if account else ()
        missing = tuple(scope for scope in self._needed_scopes if scope not in granted)
        renewal_failed = bool(account and account.renewal_failed_at)
        return LoginState(account is not None, missing, renewal_failed)


def _waiting(
    steps: Sequence[JobStep], refusals: Sequence[RateLimit], now: datetime
) -> tuple[Waiting, ...]:
    """Say what the source is waiting for: the next step to go on, and the refusals on record."""
    soonest: dict[WaitReason, datetime] = {}
    for step in steps:
        until, reason = step.not_before, step.wait_reason
        if step.state is JobState.waiting and reason and until and until > now:
            soonest[reason] = min(until, soonest.get(reason, until))
    found = [Waiting(reason, until) for reason, until in soonest.items()]
    found += [
        Waiting(WaitReason.quota, limit.resets_at, limit.endpoint_group) for limit in refusals
    ]
    return tuple(sorted(found, key=lambda wait: (wait.until, wait.reason, wait.endpoint)))


def _login_problem(login: LoginState) -> str:
    if not login.logged_in:
        return "not logged in"
    if login.renewal_failed:
        return "Spotify refused to renew the login"
    if login.missing_scopes:
        return f"the login lacks {', '.join(login.missing_scopes)}"
    return ""


def _attention(
    sources: Sequence[SourceState], failed: Sequence[Job], build: BuildOverview
) -> tuple[Attention, ...]:
    found = [
        Attention(AttentionKind.login_required, message, state.source)
        for state in sources
        if state.configured and state.login and (message := _login_problem(state.login))
    ]
    if build.error:
        found.append(Attention(AttentionKind.build_failed, build.error))
    for job in failed:
        step = next(step for step in job.steps if step.state is JobState.failed)
        message = step.error or "failed"
        found.append(Attention(AttentionKind.failed_job, message, step.source, job))
    return tuple(found)
