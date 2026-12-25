"""SQL adapter for payloads."""

from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import func, literal, select, tuple_

from uyecat.domain.models import (
    DataSource,
    EntityType,
    RawCursor,
    RawPayload,
    SourceId,
)
from uyemanager.infra.db import (
    mappers,
)
from uyemanager.infra.db.chunks import (
    chunked,
)
from uyemanager.infra.db.identity import (
    REGISTRY,
)
from uyemanager.infra.db.models import (
    RawPayloadRow,
)
from uyemanager.infra.db.repository_base import (
    SqlRepositoryBase,
    _dedupe,
)


class SqlAlchemyRawPayloadRepository(SqlRepositoryBase):
    async def upsert_raw_payloads(self, payloads: Sequence[RawPayload]) -> None:
        if not payloads:
            return
        keys = await self._resolve_by_type([(p.entity_type, p.entity_source_id) for p in payloads])
        rows = _dedupe(
            [
                mappers.raw_payload_row(p, keys[(p.entity_type, p.entity_source_id.key)])
                for p in payloads
            ],
            "entity_type",
            "entity_id",
            "source",
            "endpoint",
        )
        await self._upsert(RawPayloadRow, rows)

    async def max_raw_payload_id(self) -> int:
        return (
            await self._session.execute(select(func.coalesce(func.max(RawPayloadRow.row_id), 0)))
        ).scalar_one()

    async def raw_payload_page(
        self, *, after: RawCursor | None, through_id: int, endpoint: str | None, limit: int
    ) -> list[RawPayload]:
        stmt = select(RawPayloadRow).where(RawPayloadRow.row_id <= through_id)
        if endpoint is not None:
            stmt = stmt.where(RawPayloadRow.endpoint == endpoint)
        if after is not None:
            stmt = stmt.where(
                tuple_(RawPayloadRow.fetched_at, RawPayloadRow.row_id)
                > tuple_(literal(after.fetched_at), literal(after.row_id))
            )
        rows = (
            (
                await self._session.execute(
                    stmt.order_by(RawPayloadRow.fetched_at, RawPayloadRow.row_id).limit(limit)
                )
            )
            .scalars()
            .all()
        )
        external_ids: dict[tuple[EntityType, DataSource, int], str] = {}
        by_type_source: dict[tuple[EntityType, DataSource], set[int]] = defaultdict(set)
        for row in rows:
            by_type_source[(row.entity_type, row.source)].add(row.entity_id)
        for (entity_type, source), entity_ids in by_type_source.items():
            tables = REGISTRY[entity_type]
            external = tables.external.__table__
            for ids in chunked(sorted(entity_ids)):
                pairs = (
                    await self._session.execute(
                        select(external.c[tables.fk], external.c.external_id).where(
                            external.c.source == source,
                            external.c[tables.fk].in_(ids),
                        )
                    )
                ).all()
                external_ids.update(
                    ((entity_type, source, internal_id), value) for internal_id, value in pairs
                )
        return [
            RawPayload(
                entity_type=row.entity_type,
                entity_source_id=SourceId(
                    value=external_ids[(row.entity_type, row.source, row.entity_id)],
                    source=row.source,
                ),
                endpoint=row.endpoint,
                payload=row.payload,
                fetched_at=row.fetched_at,
                row_id=row.row_id,
            )
            for row in rows
        ]

    async def _resolve_by_type(
        self, pairs: Sequence[tuple[EntityType, SourceId]]
    ) -> dict[tuple[EntityType, tuple[DataSource, str]], int]:
        """Resolve a mixed bag of entity types in one batch per type."""
        by_type: dict[EntityType, list[SourceId]] = {}
        for entity_type, source_id in pairs:
            by_type.setdefault(entity_type, []).append(source_id)
        resolved: dict[tuple[EntityType, tuple[DataSource, str]], int] = {}
        for entity_type, source_ids in by_type.items():
            for value, internal_id in (
                await self._identity.resolve(entity_type, source_ids)
            ).items():
                resolved[(entity_type, value)] = internal_id
        return resolved
