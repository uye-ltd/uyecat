"""SQL adapter for provenance."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from spotify_scraper.domain.models import (
    EntityLink,
    EntityType,
    ScrapeTask,
    SourceId,
    TaskEntityRole,
    TaskSource,
)
from spotify_scraper.infra.db import mappers
from spotify_scraper.infra.db.bandcamp.models import BandcampTaskEntityRow
from spotify_scraper.infra.db.chunks import chunked
from spotify_scraper.infra.db.discogs.models import DiscogsTaskEntityRow
from spotify_scraper.infra.db.models import (
    TaskEntityRow,
    TaskRow,
)
from spotify_scraper.infra.db.repository_base import SqlRepositoryBase, _dedupe

_TASK_ENTITIES: Mapping[TaskSource, type[Any]] = {
    TaskSource.spotify: TaskEntityRow,
    TaskSource.discogs: DiscogsTaskEntityRow,
    TaskSource.bandcamp: BandcampTaskEntityRow,
}


class SqlAlchemyProvenanceRepository(SqlRepositoryBase):
    async def link_entities(
        self,
        task_id: UUID,
        entity_type: EntityType,
        links: Sequence[EntityLink],
    ) -> None:
        """Record that *task_id* saw these entities, keeping every earlier task's rows.

        Append-only on purpose: a conflict within the same task refreshes ``last_seen_at``,
        ``role`` and ``added_at``, leaves ``first_seen_at`` alone, and never deletes. Rows
        belonging to other tasks are untouched, so provenance accumulates.
        """
        if not links:
            return
        now = self._clock()
        keys = await self._identity.resolve(entity_type, [link.source_id for link in links])
        rows = _dedupe(
            [
                {
                    "task_id": task_id,
                    "entity_type": entity_type,
                    "entity_id": keys[link.source_id.key],
                    "role": link.role,
                    "added_at": link.added_at,
                    "first_seen_at": now,
                    "last_seen_at": now,
                }
                for link in links
            ],
            "task_id",
            "entity_type",
            "entity_id",
        )
        for chunk in chunked(rows):
            statement = pg_insert(TaskEntityRow).values(chunk)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["task_id", "entity_type", "entity_id"],
                    set_={
                        "last_seen_at": statement.excluded.last_seen_at,
                        # Roles only ever get more specific, so ordering cannot demote one.
                        "role": case(
                            (
                                statement.excluded.role == TaskEntityRole.discovered,
                                TaskEntityRow.role,
                            ),
                            else_=statement.excluded.role,
                        ),
                        "added_at": func.coalesce(
                            statement.excluded.added_at, TaskEntityRow.added_at
                        ),
                    },
                )
            )

    async def task_entity_counts(
        self, task_id: UUID, source: TaskSource = TaskSource.spotify
    ) -> dict[str, int]:
        model = _TASK_ENTITIES.get(source)
        if model is None:  # a catalog build sees every entity there is, so it links none
            return {}
        stmt = (
            select(model.entity_type, func.count())
            .where(model.task_id == task_id)
            .group_by(model.entity_type)
        )
        rows = (await self._session.execute(stmt)).all()
        return {str(entity_type): total for entity_type, total in rows}

    async def tasks_for_entity(
        self,
        entity_type: EntityType,
        source_id: SourceId,
    ) -> list[ScrapeTask]:
        keys = await self._identity.resolve(entity_type, [source_id], create=False)
        internal_id = keys.get(source_id.key)
        if internal_id is None:
            return []
        stmt = (
            select(TaskRow)
            .join(TaskEntityRow, TaskEntityRow.task_id == TaskRow.id)
            .where(TaskEntityRow.entity_type == entity_type)
            .where(TaskEntityRow.entity_id == internal_id)
            .order_by(TaskRow.started_at.desc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [mappers.to_task(row) for row in rows]
