"""SQL adapter for the Discogs repository port."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import InstrumentedAttribute

from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRawPayload,
    DiscogsRelease,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ListingPage,
    PendingMaster,
    ReleaseArtist,
    ReleaseFormat,
    ReleaseIdentifier,
    ReleaseLabel,
    ReleaseTrack,
    SyncState,
)
from uyemanager.infra.db.chunks import (
    chunked,
)
from uyemanager.infra.db.discogs import (
    mappers,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsLabelRow,
    DiscogsMasterListingRow,
    DiscogsMasterRow,
    DiscogsRawPayloadRow,
    DiscogsReleaseArtistRow,
    DiscogsReleaseFormatRow,
    DiscogsReleaseIdentifierRow,
    DiscogsReleaseLabelRow,
    DiscogsReleaseListingRow,
    DiscogsReleaseRow,
    DiscogsReleaseTrackRow,
    DiscogsSyncStateRow,
)
from uyemanager.infra.db.repository_base import (
    SqlWriteBase,
    _dedupe,
    _runs_by_key,
)

_ENTITY_ROWS: dict[DiscogsEntityType, type[Any]] = {
    DiscogsEntityType.artist: DiscogsArtistRow,
    DiscogsEntityType.label: DiscogsLabelRow,
    DiscogsEntityType.master: DiscogsMasterRow,
    DiscogsEntityType.release: DiscogsReleaseRow,
}


class SqlAlchemyDiscogsRepository(SqlWriteBase):
    async def _insert_stubs(self, model: type[Any], rows: Sequence[dict[str, Any]]) -> None:
        """Insert rows for ids not seen yet; a stub may refine a stub but never a fetched row."""
        for group in _runs_by_key(rows, "id"):
            for chunk in chunked(group):
                statement = pg_insert(model).values(chunk)
                refined = [k for k in chunk[0] if k not in ("id", "is_stub", "fetched_at")]
                if not refined:
                    await self._session.execute(statement.on_conflict_do_nothing())
                    continue
                await self._session.execute(
                    statement.on_conflict_do_update(
                        index_elements=["id"],
                        set_={k: statement.excluded[k] for k in refined},
                        where=model.is_stub.is_(True),
                    )
                )

    async def upsert_artists(self, artists: Sequence[DiscogsArtist]) -> None:
        now = self._clock()
        full = [a for a in artists if not a.is_stub]
        await self._insert_stubs(
            DiscogsArtistRow, [_stub(a.id, name=a.name) for a in artists if a.is_stub]
        )
        await self._upsert(DiscogsArtistRow, [mappers.artist_row(a, now) for a in full])

    async def upsert_labels(self, labels: Sequence[DiscogsLabel]) -> None:
        now = self._clock()
        parents = [
            _stub(label.parent_label_id, name=label.parent_label_name)
            for label in labels
            if mappers.ref(label.parent_label_id) and label.parent_label_id != label.id
        ]
        await self._insert_stubs(DiscogsLabelRow, parents)
        await self._insert_stubs(
            DiscogsLabelRow, [_stub(lb.id, name=lb.name) for lb in labels if lb.is_stub]
        )
        # A label that is both a parent and in this batch: the full row follows its stub.
        await self._upsert(
            DiscogsLabelRow, [mappers.label_row(lb, now) for lb in labels if not lb.is_stub]
        )

    async def upsert_masters(self, masters: Sequence[DiscogsMaster]) -> None:
        now = self._clock()
        await self._insert_stubs(
            DiscogsMasterRow,
            [_stub(m.id, title=m.title, year=m.year) for m in masters if m.is_stub],
        )
        await self._upsert(
            DiscogsMasterRow, [mappers.master_row(m, now) for m in masters if not m.is_stub]
        )

    async def upsert_release(self, release: DiscogsRelease) -> None:
        now = self._clock()
        master_id = mappers.ref(release.master_id)
        if master_id is not None:
            await self._insert_stubs(DiscogsMasterRow, [_stub(master_id)])
        await self._insert_stubs(
            DiscogsArtistRow,
            [_stub(a.artist_id, name=a.name) for a in release.artists if mappers.ref(a.artist_id)],
        )
        await self._insert_stubs(
            DiscogsLabelRow,
            [_stub(lb.label_id, name=lb.name) for lb in release.labels if mappers.ref(lb.label_id)],
        )
        if release.is_stub:
            await self._insert_stubs(
                DiscogsReleaseRow,
                [_stub(release.id, title=release.title, year=release.year, master_id=master_id)],
            )
            return
        await self._upsert(DiscogsReleaseRow, [mappers.release_row(release, now)])
        rid = [release.id]
        await self._replace_children(
            DiscogsReleaseArtistRow,
            DiscogsReleaseArtistRow.release_id,
            rid,
            mappers.artist_rows(release.id, release.artists),
        )
        await self._replace_children(
            DiscogsReleaseLabelRow,
            DiscogsReleaseLabelRow.release_id,
            rid,
            mappers.label_rows(release.id, release.labels),
        )
        await self._replace_children(
            DiscogsReleaseFormatRow,
            DiscogsReleaseFormatRow.release_id,
            rid,
            mappers.format_rows(release.id, release.formats),
        )
        await self._replace_children(
            DiscogsReleaseIdentifierRow,
            DiscogsReleaseIdentifierRow.release_id,
            rid,
            mappers.identifier_rows(release.id, release.identifiers),
        )
        await self._replace_children(
            DiscogsReleaseTrackRow,
            DiscogsReleaseTrackRow.release_id,
            rid,
            mappers.track_rows(release.id, release.tracks),
        )

    async def record_listing_page(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        releases: Sequence[ListedRelease],
        *,
        page: int,
        total_pages: int | None,
        masters: Sequence[ListedMaster] = (),
    ) -> None:
        now = self._clock()
        await self._link_releases(target_type, target_id, releases)
        await self._insert_stubs(
            DiscogsMasterRow,
            [
                _stub(m.id, title=m.title, year=m.year, main_release_id=m.main_release_id)
                for m in masters
            ],
        )
        master_links = _dedupe(
            [
                {
                    "target_type": target_type.value,
                    "target_id": target_id,
                    "master_id": m.id,
                    "role": m.role,
                }
                for m in masters
            ],
            "master_id",
        )
        for chunk in chunked(master_links):
            await self._session.execute(
                pg_insert(DiscogsMasterListingRow).values(chunk).on_conflict_do_nothing()
            )
        done = total_pages is not None and page >= total_pages
        statement = pg_insert(DiscogsSyncStateRow).values(
            target_type=target_type.value,
            target_id=target_id,
            next_page=page + 1,
            total_pages=total_pages,
            started_at=now,
            updated_at=now,
            completed_at=now if done else None,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["target_type", "target_id"],
                set_={
                    "next_page": statement.excluded.next_page,
                    "total_pages": statement.excluded.total_pages,
                    "updated_at": now,
                    "completed_at": statement.excluded.completed_at,
                },
            )
        )

    async def _link_releases(
        self, target_type: DiscogsTarget, target_id: int, releases: Sequence[ListedRelease]
    ) -> None:
        await self._insert_stubs(
            DiscogsMasterRow,
            [_stub(m) for m in {r.master_id for r in releases if mappers.ref(r.master_id)}],
        )
        await self._insert_stubs(
            DiscogsReleaseRow,
            [
                _stub(r.id, title=r.title, year=r.year, master_id=mappers.ref(r.master_id))
                for r in releases
            ],
        )
        links = _dedupe(
            [
                {
                    "target_type": target_type.value,
                    "target_id": target_id,
                    "release_id": r.id,
                    "role": r.role,
                }
                for r in releases
            ],
            "release_id",
        )
        for chunk in chunked(links):
            await self._session.execute(
                pg_insert(DiscogsReleaseListingRow).values(chunk).on_conflict_do_nothing()
            )

    async def pending_masters(
        self, target_type: DiscogsTarget, target_id: int, *, limit: int | None = None
    ) -> list[PendingMaster]:
        statement = (
            select(
                DiscogsMasterRow.id,
                DiscogsMasterRow.versions_next_page,
                DiscogsMasterListingRow.role,
            )
            .join(DiscogsMasterListingRow, DiscogsMasterListingRow.master_id == DiscogsMasterRow.id)
            .where(
                DiscogsMasterListingRow.target_type == target_type.value,
                DiscogsMasterListingRow.target_id == target_id,
                DiscogsMasterRow.gone_at.is_(None),
                DiscogsMasterRow.versions_completed_at.is_(None),
            )
            .order_by(DiscogsMasterRow.id)
        )
        if limit is not None:
            statement = statement.limit(limit)
        rows = (await self._session.execute(statement)).all()
        return [PendingMaster(id=r[0], next_page=r[1], role=r[2]) for r in rows]

    async def record_master_versions_page(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        master_id: int,
        page: ListingPage,
        *,
        role: str = "",
    ) -> None:
        now = self._clock()
        editions = [
            ListedRelease(id=r.id, title=r.title, year=r.year, master_id=master_id, role=role)
            for r in page.releases
        ]
        await self._link_releases(target_type, target_id, editions)
        done = page.page >= page.total_pages or not page.releases
        await self._session.execute(
            update(DiscogsMasterRow)
            .where(DiscogsMasterRow.id == master_id)
            .values(
                versions_next_page=page.page + 1,
                versions_completed_at=now if done else None,
            )
        )

    async def link_known_editions(self, target_type: DiscogsTarget, target_id: int) -> list[int]:
        editions = (
            select(
                DiscogsMasterListingRow.target_type,
                DiscogsMasterListingRow.target_id,
                DiscogsReleaseRow.id,
                DiscogsMasterListingRow.role,
            )
            .join(
                DiscogsReleaseRow,
                DiscogsReleaseRow.master_id == DiscogsMasterListingRow.master_id,
            )
            .where(
                DiscogsMasterListingRow.target_type == target_type.value,
                DiscogsMasterListingRow.target_id == target_id,
            )
        )
        statement = (
            pg_insert(DiscogsReleaseListingRow)
            .from_select(["target_type", "target_id", "release_id", "role"], editions)
            .on_conflict_do_nothing()
            .returning(DiscogsReleaseListingRow.release_id)
        )
        return list((await self._session.scalars(statement)).all())

    async def mark_gone(self, entity_type: DiscogsEntityType, entity_id: int) -> None:
        now = self._clock()
        if entity_type is DiscogsEntityType.release:
            await self._session.execute(
                update(DiscogsReleaseRow)
                .where(DiscogsReleaseRow.id == entity_id)
                .values(gone_at=now)
            )
        elif entity_type is DiscogsEntityType.master:
            await self._session.execute(
                update(DiscogsMasterRow).where(DiscogsMasterRow.id == entity_id).values(gone_at=now)
            )
        else:
            raise ValueError(f"only releases and masters are tracked as gone, not {entity_type}")

    async def unfetched_release_ids(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        *,
        after_id: int = 0,
        limit: int | None = None,
    ) -> list[int]:
        statement = (
            select(DiscogsReleaseListingRow.release_id)
            .join(DiscogsReleaseRow, DiscogsReleaseRow.id == DiscogsReleaseListingRow.release_id)
            .outerjoin(
                DiscogsSyncStateRow,
                and_(
                    DiscogsSyncStateRow.target_type == DiscogsReleaseListingRow.target_type,
                    DiscogsSyncStateRow.target_id == DiscogsReleaseListingRow.target_id,
                ),
            )
            .where(
                DiscogsReleaseListingRow.target_type == target_type.value,
                DiscogsReleaseListingRow.target_id == target_id,
                DiscogsReleaseListingRow.release_id > after_id,
                DiscogsReleaseRow.gone_at.is_(None),
                or_(
                    DiscogsReleaseRow.is_stub.is_(True),
                    DiscogsReleaseRow.fetched_at < DiscogsSyncStateRow.refetch_before,
                ),
            )
            .order_by(DiscogsReleaseListingRow.release_id)
        )
        if limit is not None:
            statement = statement.limit(limit)
        return list((await self._session.scalars(statement)).all())

    async def get_sync_state(self, target_type: DiscogsTarget, target_id: int) -> SyncState | None:
        row = await self._session.get(DiscogsSyncStateRow, (target_type.value, target_id))
        if row is None:
            return None
        return SyncState(
            target_type=DiscogsTarget(row.target_type),
            target_id=row.target_id,
            next_page=row.next_page,
            total_pages=row.total_pages,
            started_at=row.started_at,
            completed_at=row.completed_at,
            updated_at=row.updated_at,
        )

    async def reset_sync_state(self, target_type: DiscogsTarget, target_id: int) -> None:
        await self._restart_listing(target_type, target_id, refetch_before=self._clock())
        listed_releases = select(DiscogsReleaseListingRow.release_id).where(
            DiscogsReleaseListingRow.target_type == target_type.value,
            DiscogsReleaseListingRow.target_id == target_id,
        )
        # Releases before masters, and each by id, as a listing page writes them.
        await self._session.execute(
            update(DiscogsReleaseRow)
            .where(DiscogsReleaseRow.id.in_(_locked_in_order(DiscogsReleaseRow, listed_releases)))
            .values(gone_at=None)
        )
        await self._restart_versions(target_type, target_id, gone_at=None)

    async def refresh_listing(self, target_type: DiscogsTarget, target_id: int) -> None:
        await self._restart_listing(target_type, target_id)
        await self._restart_versions(target_type, target_id)

    async def _restart_listing(
        self, target_type: DiscogsTarget, target_id: int, **columns: datetime
    ) -> None:
        now = self._clock()
        restarted = {
            "next_page": 1,
            "total_pages": None,
            "started_at": now,
            "updated_at": now,
            "completed_at": None,
            **columns,
        }
        await self._session.execute(
            pg_insert(DiscogsSyncStateRow)
            .values(target_type=target_type.value, target_id=target_id, **restarted)
            .on_conflict_do_update(index_elements=["target_type", "target_id"], set_=restarted)
        )

    async def _restart_versions(
        self, target_type: DiscogsTarget, target_id: int, **columns: None
    ) -> None:
        listed_masters = select(DiscogsMasterListingRow.master_id).where(
            DiscogsMasterListingRow.target_type == target_type.value,
            DiscogsMasterListingRow.target_id == target_id,
        )
        await self._session.execute(
            update(DiscogsMasterRow)
            .where(DiscogsMasterRow.id.in_(_locked_in_order(DiscogsMasterRow, listed_masters)))
            .values(versions_next_page=1, versions_completed_at=None, **columns)
        )

    async def upsert_raw_payloads(self, payloads: Sequence[DiscogsRawPayload]) -> None:
        now = self._clock()
        rows = _dedupe(
            [
                {
                    "entity_type": p.entity_type.value,
                    "entity_id": p.entity_id,
                    "endpoint": p.endpoint,
                    "payload": p.payload,
                    "fetched_at": p.fetched_at or now,
                }
                for p in payloads
            ],
            "entity_type",
            "entity_id",
            "endpoint",
        )
        for chunk in chunked(rows):
            statement = pg_insert(DiscogsRawPayloadRow).values(chunk)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["entity_type", "entity_id", "endpoint"],
                    set_={
                        "payload": statement.excluded.payload,
                        "fetched_at": statement.excluded.fetched_at,
                    },
                )
            )

    async def max_raw_payload_id(self) -> int:
        return await self._session.scalar(select(func.max(DiscogsRawPayloadRow.id))) or 0

    async def raw_payload_page(
        self, *, after_id: int, through_id: int, limit: int
    ) -> list[DiscogsRawPayload]:
        statement = (
            select(DiscogsRawPayloadRow)
            .where(DiscogsRawPayloadRow.id > after_id, DiscogsRawPayloadRow.id <= through_id)
            .order_by(DiscogsRawPayloadRow.id)
            .limit(limit)
        )
        return [
            DiscogsRawPayload(
                entity_type=DiscogsEntityType(row.entity_type),
                entity_id=row.entity_id,
                endpoint=row.endpoint,
                payload=row.payload,
                fetched_at=row.fetched_at,
                row_id=row.id,
            )
            for row in await self._session.scalars(statement)
        ]

    async def fetched_at(self, entity_type: DiscogsEntityType, entity_id: int) -> datetime | None:
        model = _ENTITY_ROWS[entity_type]
        return await self._session.scalar(select(model.fetched_at).where(model.id == entity_id))

    async def get_artist(self, artist_id: int) -> DiscogsArtist | None:
        row = await self._session.get(DiscogsArtistRow, artist_id)
        return mappers.artist_from(row) if row else None

    async def get_label(self, label_id: int) -> DiscogsLabel | None:
        row = await self._session.get(DiscogsLabelRow, label_id)
        if row is None:
            return None
        parent = (
            await self._session.get(DiscogsLabelRow, row.parent_label_id)
            if row.parent_label_id
            else None
        )
        return mappers.label_from(row, parent.name if parent else "")

    async def get_master(self, master_id: int) -> DiscogsMaster | None:
        row = await self._session.get(DiscogsMasterRow, master_id)
        return mappers.master_from(row) if row else None

    async def get_release(self, release_id: int) -> DiscogsRelease | None:
        row = await self._session.get(DiscogsReleaseRow, release_id)
        if row is None:
            return None

        async def children(model: type[Any], order: InstrumentedAttribute[int]) -> list[Any]:
            statement = select(model).where(model.release_id == release_id).order_by(order)
            return list((await self._session.scalars(statement)).all())

        artists = await children(DiscogsReleaseArtistRow, DiscogsReleaseArtistRow.position)
        labels = await children(DiscogsReleaseLabelRow, DiscogsReleaseLabelRow.position)
        formats = await children(DiscogsReleaseFormatRow, DiscogsReleaseFormatRow.position)
        identifiers = await children(
            DiscogsReleaseIdentifierRow, DiscogsReleaseIdentifierRow.position
        )
        tracks = await children(DiscogsReleaseTrackRow, DiscogsReleaseTrackRow.sequence)
        return DiscogsRelease(
            id=row.id,
            title=row.title,
            master_id=row.master_id,
            country=row.country,
            released=row.released,
            year=row.year,
            status=row.status,
            data_quality=row.data_quality,
            artists=tuple(
                ReleaseArtist(
                    name=a.name,
                    artist_id=a.artist_id,
                    anv=a.anv,
                    join=a.join,
                    role=a.role,
                    tracks=a.tracks,
                    is_extra=a.is_extra,
                )
                for a in artists
            ),
            labels=tuple(
                ReleaseLabel(name=x.name, label_id=x.label_id, catno=x.catno) for x in labels
            ),
            formats=tuple(
                ReleaseFormat(
                    name=f.name, qty=f.qty, text=f.text, descriptions=tuple(f.descriptions)
                )
                for f in formats
            ),
            identifiers=tuple(
                ReleaseIdentifier(type=i.type, value=i.value, description=i.description)
                for i in identifiers
            ),
            tracks=tuple(
                ReleaseTrack(title=t.title, position=t.position, type=t.type, duration=t.duration)
                for t in tracks
            ),
            is_stub=row.is_stub,
            fetched_at=row.fetched_at,
        )


def _locked_in_order(model: type[Any], ids: Select[tuple[int]]) -> Select[tuple[int]]:
    """Those *ids*, their rows locked from the lowest up; an UPDATE alone keeps to no order."""
    return (
        select(model.id).where(model.id.in_(ids)).order_by(model.id).with_for_update(key_share=True)
    )


def _stub(entity_id: int | None, **columns: object) -> dict[str, Any]:
    """Build a placeholder row. Empty names are dropped so they never overwrite a known one."""
    row: dict[str, Any] = {"id": entity_id, "is_stub": True, "fetched_at": None}
    row.update({k: v for k, v in columns.items() if v not in ("", None)})
    return row
