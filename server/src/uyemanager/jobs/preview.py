"""What a job would be about and what it would cost, asked of the sources before it is made.

First the candidates: a name is looked up in every source chosen, a link in its own, and the name
found there in the others. The user confirms one for each. Then the price of the confirmed.

Nothing is stored but the requests spent. A source that cannot answer says why and does not keep
the others from answering.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from uyecat.domain.discogs import (
    parse_discogs_url,
)
from uyecat.domain.errors import (
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.jobs.goals import (
    GOALS,
    SubjectKind,
    complete,
    refusal,
)
from uyemanager.jobs.models import (
    Goal,
    InvalidJobError,
    JobRequest,
    Subject,
)
from uyemanager.jobs.ports import (
    JobUnitOfWorkFactory,
)
from uyemanager.jobs.settings import (
    ScanSettings,
    read_settings,
)
from uyemanager.jobs.usage import (
    WINDOW,
    hour_of,
)


class ProblemKind(StrEnum):
    # There is no login or token, or the source does not take it.
    login = "login"
    # The source refuses requests until a known time.
    quota = "quota"
    error = "error"
    # This server does not do it, whatever the source says.
    disabled = "disabled"


@dataclass(frozen=True, slots=True)
class Problem:
    """Why a source could not answer."""

    message: str
    kind: ProblemKind = ProblemKind.error
    retry_at: datetime | None = None

    @classmethod
    def of(cls, exc: ScraperError) -> Problem:
        if isinstance(exc, QuotaExhaustedError):
            return cls(str(exc), ProblemKind.quota, exc.resets_at)
        kind = ProblemKind.login if isinstance(exc, NotAuthorizedError) else ProblemKind.error
        return cls(str(exc), kind)


@dataclass(frozen=True, slots=True)
class Candidates:
    found: tuple[Subject, ...] = ()
    # Why there are none, if the source could not be asked.
    problem: Problem | None = None


@dataclass(frozen=True, slots=True)
class Cost:
    """Requests and time of a first run that finds nothing stored yet.

    ``None`` is "not known", never a guess. ``at_least`` says that some of the work shows only
    once it has begun, as the editions of a master do.
    """

    requests: int | None = None
    at_least: bool = False
    seconds: float | None = None
    problem: Problem | None = None
    # The artist or label confirmed for it is hidden: ask before making the job.
    hidden: bool = False


class SourcePreview(Protocol):
    """One source, asked live."""

    @property
    def request_count(self) -> int: ...

    async def find(self, kind: SubjectKind, query: str) -> Sequence[Subject]:
        """Look a name or a link of this source up."""
        ...

    async def cost(self, request: JobRequest, settings: ScanSettings) -> Cost:
        """Price a complete request; the time is worked out by the caller."""
        ...


def source_of_link(query: str) -> TaskSource | None:
    """Say whose link this is. Bandcamp pages have domains of their own, so it gets the rest."""
    text = query.strip().casefold()
    if text.startswith("spotify:") or "open.spotify.com/" in text:
        return TaskSource.spotify
    if parse_discogs_url(text):
        return TaskSource.discogs
    return TaskSource.bandcamp if text.startswith(("http://", "https://")) else None


class PreviewJobUseCase:
    """*rates* are the requests a second each source is asked at most."""

    def __init__(
        self,
        sources: Mapping[TaskSource, SourcePreview],
        uow_factory: JobUnitOfWorkFactory,
        *,
        rates: Mapping[TaskSource, float],
        allow_undocumented: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sources = sources
        self._uow_factory = uow_factory
        self._rates = rates
        self._allow_undocumented = allow_undocumented
        self._clock = clock
        self._noted: dict[TaskSource, int] = {}

    async def find(
        self, goal: Goal, sources: Sequence[TaskSource], query: str = ""
    ) -> dict[TaskSource, Candidates]:
        """Return the candidates of each source. A goal about nothing in particular has none."""
        spec = GOALS[goal]
        if spec.subject is None:
            return {}
        if foreign := [source.value for source in sources if source not in spec.sources]:
            raise InvalidJobError(f"{', '.join(foreign)} cannot do this")
        query = query.strip()
        linked = source_of_link(query)
        if linked and linked not in spec.sources:
            raise InvalidJobError(f"a link of {linked} does not fit here")
        if not query and spec.subject is not SubjectKind.me:
            raise InvalidJobError("give a name or a link")
        try:
            return await self._find(goal, sources, query, linked)
        finally:
            await self._note_usage()

    async def _find(
        self,
        goal: Goal,
        sources: Sequence[TaskSource],
        query: str,
        linked: TaskSource | None,
    ) -> dict[TaskSource, Candidates]:
        if linked is None:
            answers = await asyncio.gather(*(self._ask(source, goal, query) for source in sources))
            return dict(zip(sources, answers, strict=True))
        first = await self._ask(linked, goal, query)
        others = [source for source in sources if source is not linked]
        if first.found:
            name = first.found[0].name
            answers = await asyncio.gather(*(self._ask(source, goal, name) for source in others))
        else:
            unread = Candidates(
                problem=Problem("the link could not be read, so there is no name to look up")
            )
            answers = [unread for _ in others]
        found = {linked: first, **dict(zip(others, answers, strict=True))}
        return {source: found[source] for source in sources}

    def _refused(self, goal: Goal, source: TaskSource) -> Problem | None:
        why = refusal(goal, source, allow_undocumented=self._allow_undocumented)
        return Problem(why, ProblemKind.disabled) if why else None

    async def _ask(self, source: TaskSource, goal: Goal, query: str) -> Candidates:
        if refused := self._refused(goal, source):
            return Candidates(problem=refused)
        kind = GOALS[goal].subject
        assert kind is not None
        try:
            return Candidates(tuple(await self._sources[source].find(kind, query)))
        except ScraperError as exc:
            return Candidates(problem=Problem.of(exc))

    async def cost(self, request: JobRequest) -> dict[TaskSource, Cost]:
        """Price a request as it would be created."""
        request = complete(request)
        async with self._uow_factory() as uow:
            settings = read_settings(await uow.settings.read())
            hidden = await uow.hidden.sources(request.goal, request.subjects)
        try:
            costs = await asyncio.gather(
                *(self._price(source, request, settings) for source in request.sources)
            )
        finally:
            await self._note_usage()
        return {
            source: replace(cost, hidden=source in hidden)
            for source, cost in zip(request.sources, costs, strict=True)
        }

    async def _price(self, source: TaskSource, request: JobRequest, settings: ScanSettings) -> Cost:
        if refused := self._refused(request.goal, source):
            return Cost(problem=refused)
        try:
            cost = await self._sources[source].cost(request, settings)
        except ScraperError as exc:
            return Cost(problem=Problem.of(exc))
        if cost.requests is None:
            return cost
        ceiling = (
            settings.daily_ceiling(source) if cost.requests > settings.large_job_requests else None
        )
        seconds = duration(cost.requests, self._rates[source], ceiling)
        return Cost(cost.requests, cost.at_least, seconds)

    async def _note_usage(self) -> None:
        """Count what was asked here as small requests: it is part of what the source sees."""
        now = self._clock()
        spent = {}
        for source, preview in self._sources.items():
            total = preview.request_count
            spent[source] = total - self._noted.get(source, 0)
            self._noted[source] = total
        if not any(spent.values()):
            return
        async with self._uow_factory() as uow:
            for source, requests in spent.items():
                if requests:
                    await uow.usage.add(source, hour_of(now), large=False, requests=requests)
            await uow.commit()


def duration(requests: int, rate: float, ceiling: int | None) -> float:
    """Return the seconds a run takes, with the days it waits for a daily ceiling."""
    waits = (requests - 1) // ceiling if ceiling and requests else 0
    return waits * WINDOW.total_seconds() + (requests - waits * (ceiling or 0)) / rate
