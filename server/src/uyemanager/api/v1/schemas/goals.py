"""Goals, the request of a job, and what a preview of it answers."""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints

from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.api.v1.schemas.common import (
    SourceName,
)
from uyemanager.jobs.goals import (
    GoalSpec,
    OptionSpec,
    OptionType,
    SubjectKind,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    JobRequest,
    OptionValue,
    Subject,
)
from uyemanager.jobs.preview import (
    Candidates,
    Cost,
    Problem,
    ProblemKind,
)

# Postgres text cannot hold NUL.
_NO_NUL = r"^[^\x00]*$"
Text = Annotated[str, StringConstraints(max_length=500, pattern=_NO_NUL)]
OptionIn = StrictBool | StrictInt | Text | Annotated[list[Text], Field(max_length=20)] | None
OptionOut = bool | int | str | list[str] | None
Sources = Annotated[list[SourceName], Field(min_length=1, max_length=3)]


def option_out(value: OptionValue) -> OptionOut:
    return list(value) if isinstance(value, tuple) else value


class GoalOption(BaseModel):
    name: str
    type: OptionType
    default: OptionOut
    help: str
    choices: list[str]
    minimum: int | None
    maximum: int | None
    depth: Depth | None = Field(description="Of use only at this depth")

    @classmethod
    def of(cls, spec: OptionSpec) -> Self:
        return cls(
            name=spec.name,
            type=spec.type,
            default=option_out(spec.default),
            help=spec.help,
            choices=list(spec.choices),
            minimum=spec.minimum,
            maximum=spec.maximum,
            depth=spec.depth,
        )


class GoalSource(BaseModel):
    source: SourceName
    options: list[GoalOption]


class GoalOut(BaseModel):
    goal: Goal
    help: str
    sources: list[GoalSource] = Field(description="Several may be chosen")
    subject: SubjectKind | None = Field(description="What to look for and confirm, if anything")
    depths: list[Depth] = Field(description="One must be chosen when there are any")
    repeatable: bool

    @classmethod
    def of(cls, goal: Goal, spec: GoalSpec) -> Self:
        sources = [
            GoalSource(source=SourceName.of(source), options=[GoalOption.of(o) for o in options])
            for source, options in spec.sources.items()
        ]
        return cls(
            goal=goal,
            help=spec.help,
            sources=sources,
            subject=spec.subject,
            depths=list(spec.depths),
            repeatable=spec.repeatable,
        )


class GoalList(BaseModel):
    items: list[GoalOut]


class SubjectIn(BaseModel):
    """A candidate the user has confirmed."""

    model_config = ConfigDict(extra="ignore")

    key: Text
    name: Text
    url: Text = ""


class SubjectOut(BaseModel):
    key: str
    name: str
    url: str
    detail: str = Field(description="Helps to choose; not stored with a job")
    image_url: str = Field(description="A small picture, or empty; not stored with a job")
    followers: int | None = Field(description="Null when the source does not say")
    genres: list[str]

    @classmethod
    def of(cls, subject: Subject) -> Self:
        return cls(
            key=subject.key,
            name=subject.name,
            url=subject.url,
            detail=subject.detail,
            image_url=subject.image_url,
            followers=subject.followers,
            genres=list(subject.genres),
        )


class CandidatesQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: Goal
    sources: Sources
    query: Text = Field(default="", description="A name or a link")


class JobSpec(BaseModel):
    """What a job is asked to do."""

    model_config = ConfigDict(extra="forbid")

    goal: Goal
    sources: Sources
    query: Text = Field(default="", description="The name or link that was typed")
    subjects: dict[SourceName, SubjectIn] = Field(default_factory=dict)
    depth: Depth | None = None
    options: dict[SourceName, Annotated[dict[Text, OptionIn], Field(max_length=20)]] = Field(
        default_factory=dict
    )

    def to_request(self) -> JobRequest:
        subjects = {
            source.task_source: Subject(subject.key, subject.name, subject.url)
            for source, subject in self.subjects.items()
        }
        options: dict[TaskSource, Mapping[str, OptionValue]] = {
            source.task_source: {
                name: tuple(value) if isinstance(value, list) else value
                for name, value in chosen.items()
            }
            for source, chosen in self.options.items()
        }
        sources = tuple(source.task_source for source in self.sources)
        return JobRequest(self.goal, sources, self.query, subjects, self.depth, options)


class SourceProblem(BaseModel):
    """Why a source could not answer."""

    kind: ProblemKind
    message: str
    retry_at: datetime | None

    @classmethod
    def of(cls, problem: Problem | None) -> Self | None:
        if problem is None:
            return None
        return cls(kind=problem.kind, message=problem.message, retry_at=problem.retry_at)


class SourceCandidates(BaseModel):
    source: SourceName
    found: list[SubjectOut]
    problem: SourceProblem | None


class CandidateList(BaseModel):
    """Empty for a goal that is about nothing in particular."""

    items: list[SourceCandidates]

    @classmethod
    def of(cls, found: Mapping[TaskSource, Candidates]) -> Self:
        return cls(
            items=[
                SourceCandidates(
                    source=SourceName.of(source),
                    found=[SubjectOut.of(subject) for subject in candidates.found],
                    problem=SourceProblem.of(candidates.problem),
                )
                for source, candidates in found.items()
            ]
        )


class SourceCost(BaseModel):
    """A first run that finds nothing stored yet."""

    source: SourceName
    requests: int | None = Field(description="Null when not known")
    at_least: bool = Field(description="More may show up once the work has begun")
    seconds: float | None = Field(description="With the days spent waiting for a daily ceiling")
    problem: SourceProblem | None
    hidden: bool = Field(
        description="Its artist or label is hidden: the job is not refused, but ask first"
    )


class CostList(BaseModel):
    items: list[SourceCost]

    @classmethod
    def of(cls, costs: Mapping[TaskSource, Cost]) -> Self:
        return cls(
            items=[
                SourceCost(
                    source=SourceName.of(source),
                    requests=cost.requests,
                    at_least=cost.at_least,
                    seconds=cost.seconds,
                    problem=SourceProblem.of(cost.problem),
                    hidden=cost.hidden,
                )
                for source, cost in costs.items()
            ]
        )
