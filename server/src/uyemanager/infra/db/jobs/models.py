"""The job queue, in schema ``ops`` beside the task journal. ``docs/jobs.md`` describes it."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from uyecat.domain.models import (
    TASK_KINDS,
    TaskSource,
)
from uyemanager.infra.db.models import (
    OPS_SCHEMA,
    Base,
    one_of,
)
from uyemanager.jobs.models import (
    Goal,
    JobState,
    Repeat,
    StopRequest,
    WaitReason,
)
from uyemanager.jobs.notices import (
    NoticeKind,
)

# The catalog is built by the worker itself, not by a step of a job.
_SOURCES = tuple(source for source in TASK_KINDS if source is not TaskSource.catalog)
_SOURCE_KINDS = " OR ".join(
    f"(source = '{source}' AND {one_of('kind', TASK_KINDS[source])})" for source in _SOURCES
)


class JobRow(Base):
    """``state`` is not stored: it follows from the steps."""

    __tablename__ = "jobs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    goal: Mapped[str] = mapped_column(Text)
    # The rest of the request: sources, what was typed, confirmed subjects, depth, options.
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    position: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    repeat_every: Mapped[str | None] = mapped_column(Text)
    repeat_anchor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    repeat_of: Mapped[UUID | None] = mapped_column(ForeignKey("ops.jobs.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(one_of("goal", Goal), name="goal"),
        CheckConstraint(one_of("repeat_every", Repeat), name="repeat_every"),
        CheckConstraint("(repeat_every IS NULL) = (repeat_anchor IS NULL)", name="repeat_anchor"),
        CheckConstraint(
            "next_run_at IS NULL OR (repeat_every IS NOT NULL AND finished_at IS NOT NULL)",
            name="next_run_at",
        ),
        Index("ix_jobs_finished_at", "finished_at"),
        Index(
            "ix_jobs_next_run_at",
            "next_run_at",
            postgresql_where=text("next_run_at IS NOT NULL"),
        ),
        Index("ix_jobs_repeat_of", "repeat_of"),
        {"schema": OPS_SCHEMA},
    )


class JobStepRow(Base):
    """``kind``, ``target`` and ``params`` are those the task of the step gets."""

    __tablename__ = "job_steps"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("ops.jobs.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text)
    sequence: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    unit: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    large: Mapped[bool]
    estimated_requests: Mapped[int | None] = mapped_column(Integer)
    task_id: Mapped[UUID | None] = mapped_column(ForeignKey("ops.tasks.id", ondelete="SET NULL"))
    lease_owner: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_request: Mapped[str | None] = mapped_column(Text)
    done: Mapped[int] = mapped_column(Integer)
    total: Mapped[int | None] = mapped_column(Integer)
    requests: Mapped[int] = mapped_column(Integer)
    not_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wait_reason: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(Integer)
    counters: Mapped[dict[str, int]] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("job_id", "source", "sequence"),
        CheckConstraint(one_of("source", _SOURCES), name="source"),
        CheckConstraint(_SOURCE_KINDS, name="source_kind"),
        CheckConstraint(one_of("state", JobState), name="state"),
        CheckConstraint(one_of("stop_request", StopRequest), name="stop_request"),
        CheckConstraint(one_of("wait_reason", WaitReason), name="wait_reason"),
        CheckConstraint("(state = 'running') = (lease_owner IS NOT NULL)", name="lease_owner"),
        CheckConstraint("(state = 'running') = (heartbeat_at IS NOT NULL)", name="heartbeat_at"),
        CheckConstraint("state <> 'waiting' OR not_before IS NOT NULL", name="not_before"),
        # A source is asked by one step at a time, whatever the workers believe.
        Index(
            "uq_job_steps_running_source",
            "source",
            unique=True,
            postgresql_where=text("state = 'running'"),
        ),
        Index(
            "ix_job_steps_waiting",
            "source",
            postgresql_where=text("state IN ('queued', 'waiting')"),
        ),
        {"schema": OPS_SCHEMA},
    )


class JobEventRow(Base):
    """What happened to a job, for people to read. ``id`` gives the order."""

    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("ops.jobs.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)

    __table_args__ = (Index("ix_job_events_job_id_id", "job_id", "id"), {"schema": OPS_SCHEMA})


class SettingRow(Base):
    """A scan setting that differs from its default. The user's data: `db reset` keeps it."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB(none_as_null=False))

    __table_args__ = ({"schema": OPS_SCHEMA},)


class CatalogBuildRow(Base):
    """The builds the workers make: one row, with what was asked for, the lease and the last end."""

    __tablename__ = "catalog_build"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("(lease_owner IS NULL) = (heartbeat_at IS NULL)", name="lease"),
        {"schema": OPS_SCHEMA},
    )


class ReparseRow(Base):
    """Parsing the stored responses again: one row, with the request, the lease and the last end."""

    __tablename__ = "reparse"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    # Stored responses read by the run that is on, or by the last one, and how many it began with.
    done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    total: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("(lease_owner IS NULL) = (heartbeat_at IS NULL)", name="lease"),
        {"schema": OPS_SCHEMA},
    )


class RequestUsageRow(Base):
    """Requests sent to a source in one hour, those of large steps apart."""

    __tablename__ = "request_usage"

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    hour: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    large: Mapped[bool] = mapped_column(primary_key=True)
    requests: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint(one_of("source", _SOURCES), name="source"),
        {"schema": OPS_SCHEMA},
    )


class NotificationRow(Base):
    """The outbox of the messages to the user. ``error`` is in our own words."""

    __tablename__ = "notifications"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    # Names the event, so that it is told once.
    event_key: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    silent: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dropped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("event_key"),
        CheckConstraint(one_of("kind", NoticeKind), name="kind"),
        Index(
            "ix_notifications_pending",
            "next_attempt_at",
            postgresql_where=text("sent_at IS NULL AND dropped_at IS NULL"),
        ),
        {"schema": OPS_SCHEMA},
    )
