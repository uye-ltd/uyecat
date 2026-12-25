"""SQL adapter for the ``task_entities`` of sources keyed by their own numeric ids."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import case, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    SourceEntityLink,
    TaskEntityRole,
)
from uyemanager.infra.db.chunks import (
    chunked,
)
from uyemanager.infra.db.models import (
    SourceTaskEntityMixin,
)
from uyemanager.infra.db.repository_base import (
    SqlWriteBase,
    _dedupe,
)

_WEAKEST_FIRST = (TaskEntityRole.discovered, TaskEntityRole.member, TaskEntityRole.target)


class SqlSourceProvenance(SqlWriteBase):
    def __init__(self, session: AsyncSession, model: type[SourceTaskEntityMixin]) -> None:
        super().__init__(session)
        self._model: type[Any] = model

    async def link_entities(self, task_id: UUID, links: Sequence[SourceEntityLink]) -> None:
        now = self._clock()
        rows = _dedupe(
            [
                {
                    "task_id": task_id,
                    "entity_type": link.entity_type.value,
                    "entity_id": link.entity_id,
                    "role": link.role.value,
                    "first_seen_at": now,
                    "last_seen_at": now,
                }
                # `_dedupe` keeps the last row per key, which must be the strongest role.
                for link in sorted(links, key=lambda link: _WEAKEST_FIRST.index(link.role))
            ],
            "entity_type",
            "entity_id",
        )
        for chunk in chunked(rows):
            statement = pg_insert(self._model).values(chunk)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["task_id", "entity_type", "entity_id"],
                    set_={
                        "last_seen_at": statement.excluded.last_seen_at,
                        "role": case(
                            (
                                or_(
                                    self._model.role == TaskEntityRole.target.value,
                                    statement.excluded.role == TaskEntityRole.discovered.value,
                                ),
                                self._model.role,
                            ),
                            else_=statement.excluded.role,
                        ),
                    },
                )
            )
