"""What the jobs need of the database."""

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from uyecat.domain.models import (
    TaskSource,
)
from uyecat.domain.ports import (
    TaskUnitOfWork,
)
from uyemanager.jobs.builds import (
    BuildRecord,
)
from uyemanager.jobs.models import (
    Goal,
    Job,
    JobEvent,
    JobStep,
    StopRequest,
    Subject,
)
from uyemanager.jobs.notices import (
    Notice,
    OutboxState,
    OutgoingMessage,
)
from uyemanager.jobs.reparse import (
    ReparseRecord,
)


class JobRepository(Protocol):
    """Whoever changes a job locks it first, then its steps.

    A claim is the exception: it locks one step alone, and passes over those that are locked.
    """

    async def add(self, job: Job) -> Job:
        """Store a new job and return it with the ids of its steps."""
        ...

    async def get(self, job_id: UUID, *, lock: bool = False) -> Job | None: ...

    async def save(self, job: Job) -> None:
        """Write a job that was read with ``lock``, and its steps."""
        ...

    async def unfinished(self, *, lock: bool = False) -> list[Job]:
        """Return the queue in its order."""
        ...

    async def finished(self, *, limit: int, offset: int) -> tuple[list[Job], int]:
        """Return a page of the jobs that are over, newest first, and how many there are."""
        ...

    async def failed(self, since: datetime, *, limit: int) -> list[Job]:
        """Return the jobs that ended since then with a failed step, newest first.

        Jobs the user has cancelled are not among them.
        """
        ...

    async def repeated(self) -> list[Job]:
        """Return the jobs that carry a repeat: the last of each series."""
        ...

    async def last_of_series(self, series: UUID) -> UUID | None:
        """Return the job that carries the repeat of a series."""
        ...

    async def place(self, positions: Mapping[UUID, int]) -> None: ...

    async def lock_due_repeat(self, now: datetime) -> Job | None:
        """Lock one job whose next run is due and that no other worker is starting."""
        ...

    async def lock_next_step(self, source: TaskSource, now: datetime) -> JobStep | None:
        """Lock the step of a source to run now: none while another one of it runs."""
        ...

    async def has_work(self, now: datetime) -> bool:
        """Whether a step of any source runs or could run now."""
        ...

    async def save_step(self, step: JobStep) -> None:
        """Write a locked step.

        Raises:
            SourceBusyError: another step of the source has started at the same moment.
        """
        ...

    async def touch(
        self, step: JobStep, now: datetime, *, done: int, total: int | None, requests: int
    ) -> StopRequest | None:
        """Renew a lease, note the progress and return what was asked of the step meanwhile.

        Raises:
            LeaseLostError: the step is not run under this lease any more.
        """
        ...

    async def abandoned(self, before: datetime) -> list[JobStep]:
        """Return running steps whose worker was last heard of before then."""
        ...

    async def release_ceiling(self, now: datetime) -> None:
        """Let the steps held by a daily ceiling be looked at again."""
        ...

    async def found_new(self, job_id: UUID, since: datetime) -> bool:
        """Whether its tasks saw a release that no task had seen before then."""
        ...

    async def add_events(self, events: Sequence[JobEvent]) -> None: ...

    async def events(self, job_id: UUID | None, *, after_id: int, limit: int) -> list[JobEvent]:
        """Return events of one job or of all in the order they were written."""
        ...


class SettingsRepository(Protocol):
    async def read(self) -> dict[str, Any]: ...

    async def write(self, values: Mapping[str, Any]) -> None:
        """Replace everything that is stored."""
        ...


class UsageRepository(Protocol):
    async def add(
        self, source: TaskSource, hour: datetime, *, large: bool, requests: int
    ) -> None: ...

    async def by_hour(
        self, source: TaskSource, since: datetime, *, large: bool | None = None
    ) -> dict[datetime, int]:
        """Sum the requests of each hour from *since* on; ``None`` counts large and other ones."""
        ...

    async def totals(self, since: datetime) -> dict[tuple[TaskSource, bool], int]:
        """Sum the requests of the hours from *since* on, by source and whether large."""
        ...


class HiddenRepository(Protocol):
    """What the user has hidden, as far as jobs are concerned."""

    async def sources(
        self, goal: Goal, subjects: Mapping[TaskSource, Subject]
    ) -> frozenset[TaskSource]:
        """Return the sources in which the artist or label a job is about is hidden."""
        ...


class BuildRepository(Protocol):
    async def read(self, *, lock: bool = False) -> BuildRecord: ...

    async def save(self, record: BuildRecord) -> None:
        """Write the record, which was read with ``lock``."""
        ...


class ReparseRepository(Protocol):
    async def read(self, *, lock: bool = False) -> ReparseRecord: ...

    async def save(self, record: ReparseRecord) -> None:
        """Write the record, which was read with ``lock``."""
        ...


class NoticeRepository(Protocol):
    """The outbox of the messages to the user."""

    async def add(self, notice: Notice) -> None:
        """Put a message in, unless its event is in already or no message is to be sent."""
        ...

    async def expire(self, now: datetime) -> None:
        """Give up on messages that are too old, and forget those long over."""
        ...

    async def claim(self, now: datetime, *, until: datetime) -> OutgoingMessage | None:
        """Take the next message due, counting the attempt; nobody else gets it until then."""
        ...

    async def delivered(self, message: OutgoingMessage, now: datetime) -> None: ...

    async def drop(self, message: OutgoingMessage, now: datetime, error: str) -> None: ...

    async def postpone(
        self, message: OutgoingMessage, now: datetime, *, until: datetime, error: str
    ) -> None: ...

    async def state(self) -> OutboxState: ...


class JobUnitOfWork(TaskUnitOfWork, Protocol):
    @property
    def jobs(self) -> JobRepository: ...

    @property
    def settings(self) -> SettingsRepository: ...

    @property
    def usage(self) -> UsageRepository: ...

    @property
    def builds(self) -> BuildRepository: ...

    @property
    def reparse(self) -> ReparseRepository: ...

    @property
    def hidden(self) -> HiddenRepository: ...

    @property
    def notices(self) -> NoticeRepository: ...


type JobUnitOfWorkFactory = Callable[[], JobUnitOfWork]
