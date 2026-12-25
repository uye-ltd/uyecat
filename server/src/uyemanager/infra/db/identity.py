"""Mapping provider ids onto internal ids.

Natural keys used to make this free: the API handed us the key we stored. With surrogate
keys every write first has to resolve ``SourceId`` values into internal ids, so this is the
one place that does it — batched, cached per unit of work, and shared by every entity type.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any, Final

import structlog
from sqlalchemy import Table, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    EntityType,
    SourceId,
)
from uyemanager.infra.db.chunks import (
    chunked,
)
from uyemanager.infra.db.models import (
    AlbumExternalIdRow,
    AlbumRow,
    ArtistExternalIdRow,
    ArtistRow,
    PlaylistExternalIdRow,
    PlaylistRow,
    TrackExternalIdRow,
    TrackRow,
)

log = structlog.get_logger(__name__)


class EntityTables:
    """What resolving one entity type needs."""

    __slots__ = ("entity", "external", "fk", "seed")

    def __init__(self, entity: type[Any], external: type[Any], fk: str) -> None:
        self.entity = entity
        self.external = external
        self.fk = fk
        # A multi-row INSERT needs at least one named column; ``name`` is the one every
        # entity table has, and its server default is what a bare identity row should hold.
        self.seed: dict[str, Any] = {"name": ""}


REGISTRY: Final[dict[EntityType, EntityTables]] = {
    EntityType.artist: EntityTables(ArtistRow, ArtistExternalIdRow, "artist_id"),
    EntityType.album: EntityTables(AlbumRow, AlbumExternalIdRow, "album_id"),
    EntityType.track: EntityTables(TrackRow, TrackExternalIdRow, "track_id"),
    EntityType.playlist: EntityTables(PlaylistRow, PlaylistExternalIdRow, "playlist_id"),
}

# Keyed by (entity type, source, provider id) so two sources never collide on one value.
type SourceKey = tuple[DataSource, str]
type CacheKey = tuple[EntityType, DataSource, str]


class IdentityResolver:
    """Resolves ``SourceId`` values to internal ids, minting rows for unseen ones."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._cache: dict[CacheKey, int] = {}

    async def resolve(
        self,
        entity_type: EntityType,
        source_ids: Sequence[SourceId],
        *,
        create: bool = True,
    ) -> dict[SourceKey, int]:
        """Return provider id -> internal id for *source_ids* of one entity type.

        With ``create=False`` unknown ids are simply absent from the result.
        """
        wanted = _dedupe(source_ids)
        if not wanted:
            return {}

        resolved = self._from_cache(entity_type, wanted)
        missing = [s for s in wanted if s.key not in resolved]
        if missing:
            resolved |= await self._from_database(entity_type, missing)

        missing = [s for s in wanted if s.key not in resolved]
        if missing and create:
            resolved |= await self._create(entity_type, missing)

        self._remember(entity_type, wanted, resolved)
        return resolved

    async def resolve_one(self, entity_type: EntityType, source_id: SourceId) -> int:
        """Resolve a single id, creating it if needed."""
        return (await self.resolve(entity_type, [source_id]))[source_id.key]

    def _from_cache(
        self, entity_type: EntityType, wanted: Sequence[SourceId]
    ) -> dict[SourceKey, int]:
        hits: dict[SourceKey, int] = {}
        for source_id in wanted:
            cached = self._cache.get((entity_type, *source_id.key))
            if cached is not None:
                hits[source_id.key] = cached
        return hits

    def _remember(
        self,
        entity_type: EntityType,
        wanted: Sequence[SourceId],
        resolved: dict[SourceKey, int],
    ) -> None:
        for source_id in wanted:
            internal = resolved.get(source_id.key)
            if internal is not None:
                self._cache[(entity_type, *source_id.key)] = internal

    async def _from_database(
        self, entity_type: EntityType, wanted: Sequence[SourceId]
    ) -> dict[SourceKey, int]:
        tables = REGISTRY[entity_type]
        external: Table = tables.external.__table__
        found: dict[SourceKey, int] = {}
        by_source: dict[DataSource, list[SourceId]] = defaultdict(list)
        for item in wanted:
            by_source[item.source].append(item)
        for source, items in by_source.items():
            for chunk in chunked(items):
                stmt = select(
                    external.c.source, external.c.external_id, external.c[tables.fk]
                ).where(
                    external.c.source == source,
                    external.c.external_id.in_([item.value for item in chunk]),
                )
                found.update(
                    ((row[0], row[1]), row[2]) for row in (await self._session.execute(stmt)).all()
                )
        return found

    async def _create(
        self, entity_type: EntityType, missing: Sequence[SourceId]
    ) -> dict[SourceKey, int]:
        """Mint placeholder rows, then claim their provider ids.

        A concurrent writer may win the ``ON CONFLICT DO NOTHING`` race, so the mapping is
        read back afterwards rather than assumed from what we inserted.
        """
        tables = REGISTRY[entity_type]
        entity: Table = tables.entity.__table__
        created: list[int] = []
        for chunk in chunked(missing):
            created.extend(await self._mint(entity_type, entity, chunk))

        resolved = await self._from_database(entity_type, missing)
        claimed = set(resolved.values())
        orphans = [internal for internal in created if internal not in claimed]
        if orphans:
            # Lost the race: another writer claimed the provider id first.
            await self._session.execute(entity.delete().where(entity.c.id.in_(orphans)))
            log.debug("discarded placeholder rows", entity=entity_type.value, count=len(orphans))
        return resolved

    async def _mint(
        self,
        entity_type: EntityType,
        entity: Table,
        missing: Sequence[SourceId],
    ) -> Sequence[int]:
        """Insert one chunk of placeholder rows and claim their provider ids."""
        tables = REGISTRY[entity_type]
        created = (
            (
                await self._session.execute(
                    insert(entity)
                    .values([dict(tables.seed) for _ in missing])
                    .returning(entity.c.id)
                )
            )
            .scalars()
            .all()
        )
        if len(created) != len(missing):  # pragma: no cover - guards a silent mismapping
            raise RuntimeError(
                f"minted {len(created)} {entity_type.value} rows for {len(missing)} ids"
            )
        await self._session.execute(
            pg_insert(tables.external)
            .values(_link_rows(tables, zip(missing, created, strict=True)))
            .on_conflict_do_nothing(index_elements=["source", "external_id"])
        )
        return created

    async def update_links(self, entity_type: EntityType, source_ids: Sequence[SourceId]) -> None:
        """Refresh the provider-side links (uri/href/external_url) for known ids."""
        wanted = [s for s in _dedupe(source_ids) if s.uri or s.href or s.external_url]
        if not wanted:
            return
        tables = REGISTRY[entity_type]
        internal = await self.resolve(entity_type, wanted)
        for chunk in chunked(wanted):
            statement = pg_insert(tables.external).values(
                _link_rows(tables, ((s, internal[s.key]) for s in chunk))
            )
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["source", "external_id"],
                    set_={
                        "uri": statement.excluded.uri,
                        "href": statement.excluded.href,
                        "external_url": statement.excluded.external_url,
                    },
                )
            )


def _link_rows(tables: EntityTables, pairs: Iterable[tuple[SourceId, int]]) -> list[dict[str, Any]]:
    return [
        {
            "source": source_id.source,
            "external_id": source_id.value,
            tables.fk: internal_id,
            "uri": source_id.uri,
            "href": source_id.href,
            "external_url": source_id.external_url,
        }
        for source_id, internal_id in pairs
    ]


def _dedupe(source_ids: Iterable[SourceId]) -> list[SourceId]:
    """Keep the last of each id, sorted, so that two transactions take their locks in one order."""
    unique: dict[SourceKey, SourceId] = {}
    for source_id in source_ids:
        unique[source_id.key] = source_id
    return [unique[key] for key in sorted(unique)]
