"""the job queue: ops.jobs, job_steps, job_events, settings and request_usage

Revision ID: ab1200000023
Revises: ab1200000022
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ab1200000023"
down_revision: str | Sequence[str] | None = "ab1200000022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "ops"
KINDS = {
    "spotify": (
        "artist_catalog",
        "followed_artists",
        "saved_tracks",
        "saved_albums",
        "my_playlists",
        "playlist",
        "deepen",
        "label",
    ),
    "discogs": ("artist_catalog", "label"),
    "bandcamp": ("account", "release", "artist", "label"),
}
GOALS = (
    "artist_releases",
    "artist_appearances",
    "label_releases",
    "followed_artists",
    "own_playlists",
    "saved_albums",
    "saved_tracks",
    "playlist",
    "bandcamp_account",
    "bandcamp_release",
)
STATES = (
    "queued",
    "running",
    "waiting",
    "paused",
    "succeeded",
    "partial",
    "failed",
    "cancelled",
)
TIME = sa.DateTime(timezone=True)


def _one_of(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(f"'{value}'" for value in values)})"


def _checks(table: str, **conditions: str) -> list[sa.CheckConstraint]:
    return [
        sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))
        for name, condition in conditions.items()
    ]


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("request", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("repeat_every", sa.Text(), nullable=True),
        sa.Column("repeat_anchor", TIME, nullable=True),
        sa.Column("next_run_at", TIME, nullable=True),
        sa.Column("repeat_of", sa.Uuid(), nullable=True),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("finished_at", TIME, nullable=True),
        *_checks(
            "jobs",
            goal=_one_of("goal", GOALS),
            repeat_every=_one_of("repeat_every", ("day", "week", "month")),
            repeat_anchor="(repeat_every IS NULL) = (repeat_anchor IS NULL)",
            next_run_at=(
                "next_run_at IS NULL OR (repeat_every IS NOT NULL AND finished_at IS NOT NULL)"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["repeat_of"],
            [f"{SCHEMA}.jobs.id"],
            name=op.f("fk_jobs_repeat_of_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        schema=SCHEMA,
    )
    op.create_index("ix_jobs_finished_at", "jobs", ["finished_at"], schema=SCHEMA)
    op.create_index("ix_jobs_repeat_of", "jobs", ["repeat_of"], schema=SCHEMA)
    op.create_index(
        "ix_jobs_next_run_at",
        "jobs",
        ["next_run_at"],
        schema=SCHEMA,
        postgresql_where=sa.text("next_run_at IS NOT NULL"),
    )

    op.create_table(
        "job_steps",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=True),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("large", sa.Boolean(), nullable=False),
        sa.Column("estimated_requests", sa.Integer(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("heartbeat_at", TIME, nullable=True),
        sa.Column("stop_request", sa.Text(), nullable=True),
        sa.Column("done", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("not_before", TIME, nullable=True),
        sa.Column("wait_reason", sa.Text(), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("counters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", TIME, nullable=True),
        sa.Column("finished_at", TIME, nullable=True),
        *_checks(
            "job_steps",
            source=_one_of("source", tuple(KINDS)),
            source_kind=" OR ".join(
                f"(source = '{source}' AND {_one_of('kind', kinds)})"
                for source, kinds in KINDS.items()
            ),
            state=_one_of("state", STATES),
            stop_request=_one_of("stop_request", ("pause", "cancel")),
            wait_reason=_one_of("wait_reason", ("quota", "daily_ceiling", "retry")),
            lease_owner="(state = 'running') = (lease_owner IS NOT NULL)",
            heartbeat_at="(state = 'running') = (heartbeat_at IS NOT NULL)",
            not_before="state <> 'waiting' OR not_before IS NOT NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            [f"{SCHEMA}.jobs.id"],
            name=op.f("fk_job_steps_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            [f"{SCHEMA}.tasks.id"],
            name=op.f("fk_job_steps_task_id_tasks"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_steps")),
        sa.UniqueConstraint(
            "job_id", "source", "sequence", name=op.f("uq_job_steps_job_id_source_sequence")
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_job_steps_running_source",
        "job_steps",
        ["source"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("state = 'running'"),
    )
    op.create_index(
        "ix_job_steps_waiting",
        "job_steps",
        ["source"],
        schema=SCHEMA,
        postgresql_where=sa.text("state IN ('queued', 'waiting')"),
    )

    op.create_table(
        "job_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("at", TIME, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            [f"{SCHEMA}.jobs.id"],
            name=op.f("fk_job_events_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_events")),
        schema=SCHEMA,
    )
    op.create_index("ix_job_events_job_id_id", "job_events", ["job_id", "id"], schema=SCHEMA)

    op.create_table(
        "settings",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_settings")),
        schema=SCHEMA,
    )
    op.create_table(
        "request_usage",
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("hour", TIME, nullable=False),
        sa.Column("large", sa.Boolean(), nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False),
        *_checks("request_usage", source=_one_of("source", tuple(KINDS))),
        sa.PrimaryKeyConstraint("source", "hour", "large", name=op.f("pk_request_usage")),
        schema=SCHEMA,
    )


def downgrade() -> None:
    for table in ("request_usage", "settings", "job_events", "job_steps", "jobs"):
        op.drop_table(table, schema=SCHEMA)
