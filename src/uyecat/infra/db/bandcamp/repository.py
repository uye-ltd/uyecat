"""SQL adapter for the Bandcamp repository port."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, delete, func, literal, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampAccountStatus,
    BandcampDocument,
    BandcampEntityType,
    BandcampItemType,
    BandcampRawPayload,
    BandcampRelease,
    ListedRelease,
    SyncState,
)
from uyecat.infra.db.bandcamp import mappers
from uyecat.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampListingRow,
    BandcampRawPayloadRow,
    BandcampReleaseRow,
    BandcampReleaseTagRow,
    BandcampSyncStateRow,
    BandcampTrackRow,
)
from uyecat.infra.db.chunks import chunked
from uyecat.infra.db.repository_base import SqlWriteBase, _dedupe

_STUB_KEEP = ("id", "item_type", "is_stub", "fetched_at")


class SqlAlchemyBandcampRepository(SqlWriteBase):
    async def _insert_stubs(
        self, model: type[Any], rows: Sequence[dict[str, Any]], *keys: str
    ) -> None:
        """Insert rows for keys not seen yet; a stub may refine a stub but never a fetched row."""
        merged: dict[tuple[Any, ...], dict[str, Any]] = {}
        for row in rows:
            merged.setdefault(tuple(row[k] for k in keys), {}).update(row)
        shapes: dict[frozenset[str], list[dict[str, Any]]] = {}
        for row in merged.values():
            shapes.setdefault(frozenset(row), []).append(row)
        for group in shapes.values():
            for chunk in chunked(group):
                statement = pg_insert(model).values(chunk)
                refined = [k for k in chunk[0] if k not in _STUB_KEEP]
                if not refined:
                    await self._session.execute(statement.on_conflict_do_nothing())
                    continue
                await self._session.execute(
                    statement.on_conflict_do_update(
                        index_elements=list(keys),
                        set_={k: statement.excluded[k] for k in refined},
                        where=model.is_stub.is_(True),
                    )
                )

    async def _stub_accounts(self, accounts: Sequence[BandcampAccount | int]) -> None:
        rows = []
        for account in accounts:
            if isinstance(account, int):
                rows.append(_stub(account))
            else:
                rows.append(
                    _stub(
                        account.id,
                        host=account.host,
                        name=account.name,
                        is_label=account.is_label or None,
                    )
                )
        await self._insert_stubs(BandcampAccountRow, rows, "id")

    async def upsert_accounts(self, accounts: Sequence[BandcampAccount]) -> None:
        now = self._clock()
        await self._stub_accounts([a for a in accounts if a.is_stub])
        await self._upsert(
            BandcampAccountRow, [mappers.account_row(a, now) for a in accounts if not a.is_stub]
        )

    async def upsert_release(self, release: BandcampRelease) -> None:
        now = self._clock()
        await self._stub_accounts([release.account_id])
        if release.is_stub:
            await self._insert_stubs(
                BandcampReleaseRow,
                [_release_stub(release.item_type, release.id, release.account_id, release)],
                "item_type",
                "id",
            )
            return
        # Only an artist search can tell a feature; a walk of the seller's account cannot.
        await self._upsert(
            BandcampReleaseRow, [mappers.release_row(release, now)], sticky=("is_feature",)
        )
        await self._replace_release_children(
            release.item_type,
            release.id,
            BandcampTrackRow,
            mappers.track_rows(release),
        )
        await self._replace_release_children(
            release.item_type,
            release.id,
            BandcampReleaseTagRow,
            mappers.tag_rows(release),
        )

    async def _replace_release_children(
        self,
        item_type: BandcampItemType,
        release_id: int,
        model: type[Any],
        rows: Sequence[dict[str, Any]],
    ) -> None:
        await self._session.execute(
            delete(model).where(model.item_type == item_type.value, model.release_id == release_id)
        )
        await self._insert_ignoring_conflicts(model, rows)

    async def record_listing_page(
        self,
        account_id: int,
        releases: Sequence[ListedRelease],
        *,
        page: int,
        total_pages: int | None,
        has_more: bool,
    ) -> None:
        now = self._clock()
        await self._stub_accounts([account_id, *{r.account_id for r in releases if r.account_id}])
        await self._insert_stubs(
            BandcampReleaseRow,
            [_release_stub(r.item_type, r.id, r.account_id or account_id, r) for r in releases],
            "item_type",
            "id",
        )
        links = _dedupe(
            [
                {"account_id": account_id, "item_type": r.item_type.value, "release_id": r.id}
                for r in releases
            ],
            "item_type",
            "release_id",
        )
        for chunk in chunked(links):
            await self._session.execute(
                pg_insert(BandcampListingRow).values(chunk).on_conflict_do_nothing()
            )
        statement = pg_insert(BandcampSyncStateRow).values(
            account_id=account_id,
            next_page=page + 1,
            total_pages=total_pages,
            started_at=now,
            updated_at=now,
            completed_at=None if has_more else now,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["account_id"],
                set_={
                    "next_page": statement.excluded.next_page,
                    "total_pages": statement.excluded.total_pages,
                    "updated_at": now,
                    "completed_at": statement.excluded.completed_at,
                },
            )
        )

    async def unfetched_releases(
        self,
        account_id: int,
        *,
        after: tuple[BandcampItemType, int] | None = None,
        limit: int | None = None,
    ) -> list[ListedRelease]:
        statement = (
            select(BandcampReleaseRow)
            .join(
                BandcampListingRow,
                and_(
                    BandcampListingRow.item_type == BandcampReleaseRow.item_type,
                    BandcampListingRow.release_id == BandcampReleaseRow.id,
                ),
            )
            .outerjoin(
                BandcampSyncStateRow,
                BandcampSyncStateRow.account_id == BandcampListingRow.account_id,
            )
            .where(
                BandcampListingRow.account_id == account_id,
                BandcampReleaseRow.gone_at.is_(None),
                or_(
                    BandcampReleaseRow.is_stub.is_(True),
                    BandcampReleaseRow.fetched_at < BandcampSyncStateRow.refetch_before,
                ),
            )
            .order_by(BandcampReleaseRow.item_type, BandcampReleaseRow.id)
        )
        if after is not None:
            statement = statement.where(
                tuple_(BandcampReleaseRow.item_type, BandcampReleaseRow.id)
                > tuple_(literal(after[0].value), literal(after[1]))
            )
        if limit is not None:
            statement = statement.limit(limit)
        return [mappers.listed_from(row) for row in (await self._session.scalars(statement))]

    async def mark_gone(self, item_type: BandcampItemType, release_id: int) -> None:
        await self._session.execute(
            update(BandcampReleaseRow)
            .where(
                BandcampReleaseRow.item_type == item_type.value,
                BandcampReleaseRow.id == release_id,
            )
            .values(gone_at=self._clock())
        )

    async def mark_feature(self, item_type: BandcampItemType, release_id: int) -> None:
        await self._session.execute(
            update(BandcampReleaseRow)
            .where(
                BandcampReleaseRow.item_type == item_type.value,
                BandcampReleaseRow.id == release_id,
            )
            .values(is_feature=True)
        )

    async def get_sync_state(self, account_id: int) -> SyncState | None:
        row = await self._session.get(BandcampSyncStateRow, account_id)
        if row is None:
            return None
        return SyncState(
            account_id=row.account_id,
            next_page=row.next_page,
            total_pages=row.total_pages,
            started_at=row.started_at,
            completed_at=row.completed_at,
            updated_at=row.updated_at,
        )

    async def reset_sync_state(self, account_id: int) -> None:
        now = self._clock()
        statement = pg_insert(BandcampSyncStateRow).values(
            account_id=account_id,
            next_page=1,
            started_at=now,
            updated_at=now,
            refetch_before=now,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["account_id"],
                set_={
                    "next_page": 1,
                    "total_pages": None,
                    "started_at": now,
                    "updated_at": now,
                    "completed_at": None,
                    "refetch_before": now,
                },
            )
        )
        listed = select(BandcampListingRow.item_type, BandcampListingRow.release_id).where(
            BandcampListingRow.account_id == account_id
        )
        await self._session.execute(
            update(BandcampReleaseRow)
            .where(
                BandcampReleaseRow.gone_at.is_not(None),
                tuple_(BandcampReleaseRow.item_type, BandcampReleaseRow.id).in_(listed),
            )
            .values(gone_at=None)
        )

    async def refresh_listing(self, account_id: int) -> None:
        now = self._clock()
        statement = pg_insert(BandcampSyncStateRow).values(
            account_id=account_id,
            next_page=1,
            started_at=now,
            updated_at=now,
            refetch_before=None,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["account_id"],
                set_={
                    "next_page": 1,
                    "total_pages": None,
                    "started_at": now,
                    "updated_at": now,
                    "completed_at": None,
                },
            )
        )

    async def upsert_raw_payloads(self, payloads: Sequence[BandcampRawPayload]) -> None:
        now = self._clock()
        rows = _dedupe(
            [
                {
                    "entity_type": p.entity_type.value,
                    "entity_id": p.entity_id,
                    "url": p.document.url,
                    "content_type": p.document.content_type,
                    "body": p.document.body,
                    "fetched_at": p.document.fetched_at or now,
                }
                for p in payloads
            ],
            "entity_type",
            "entity_id",
        )
        for chunk in chunked(rows):
            statement = pg_insert(BandcampRawPayloadRow).values(chunk)
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=["entity_type", "entity_id"],
                    set_={
                        "url": statement.excluded.url,
                        "content_type": statement.excluded.content_type,
                        "body": statement.excluded.body,
                        "fetched_at": statement.excluded.fetched_at,
                    },
                )
            )

    async def account_statuses(self) -> list[BandcampAccountStatus]:
        accounts = (
            await self._session.scalars(
                select(BandcampAccountRow).order_by(BandcampAccountRow.name, BandcampAccountRow.id)
            )
        ).all()
        sync = {
            row.account_id: row
            for row in (await self._session.scalars(select(BandcampSyncStateRow))).all()
        }
        stats_statement = (
            select(
                BandcampListingRow.account_id,
                func.count(BandcampListingRow.release_id),
                func.count().filter(
                    and_(
                        BandcampReleaseRow.is_stub.is_(False),
                        BandcampReleaseRow.gone_at.is_(None),
                    )
                ),
                func.count().filter(
                    and_(
                        BandcampReleaseRow.is_stub.is_(True),
                        BandcampReleaseRow.gone_at.is_(None),
                    )
                ),
                func.count().filter(BandcampReleaseRow.gone_at.is_not(None)),
            )
            .select_from(BandcampListingRow)
            .join(
                BandcampReleaseRow,
                and_(
                    BandcampListingRow.item_type == BandcampReleaseRow.item_type,
                    BandcampListingRow.release_id == BandcampReleaseRow.id,
                ),
            )
            .group_by(BandcampListingRow.account_id)
        )
        stats: dict[int, tuple[int, int, int, int]] = {}
        for account_id, listed, fetched, stubs, gone in (
            await self._session.execute(stats_statement)
        ).all():
            stats[int(account_id)] = (int(listed), int(fetched), int(stubs), int(gone))
        statuses: list[BandcampAccountStatus] = []
        for account in accounts:
            listed, fetched, stubs, gone = stats.get(account.id, (0, 0, 0, 0))
            state = sync.get(account.id)
            statuses.append(
                BandcampAccountStatus(
                    account_id=account.id,
                    name=account.name,
                    host=account.host,
                    is_label=account.is_label,
                    is_stub=account.is_stub,
                    listed=listed,
                    fetched=fetched,
                    stubs=stubs,
                    gone=gone,
                    next_page=state.next_page if state else 1,
                    total_pages=state.total_pages if state else None,
                    listing_completed=bool(state and state.completed_at is not None),
                )
            )
        return statuses

    async def max_raw_payload_id(self) -> int:
        statement = select(func.coalesce(func.max(BandcampRawPayloadRow.id), 0))
        return (await self._session.execute(statement)).scalar_one()

    async def raw_payload_page(
        self, *, after_id: int, through_id: int, limit: int
    ) -> list[BandcampRawPayload]:
        statement = (
            select(BandcampRawPayloadRow)
            .where(BandcampRawPayloadRow.id > after_id, BandcampRawPayloadRow.id <= through_id)
            .order_by(BandcampRawPayloadRow.id)
            .limit(limit)
        )
        rows = (await self._session.scalars(statement)).all()
        return [
            BandcampRawPayload(
                entity_type=BandcampEntityType(row.entity_type),
                entity_id=row.entity_id,
                document=BandcampDocument(
                    url=row.url,
                    body=row.body,
                    content_type=row.content_type,
                    fetched_at=row.fetched_at,
                ),
                row_id=row.id,
            )
            for row in rows
        ]

    async def get_account(self, account_id: int) -> BandcampAccount | None:
        row = await self._session.get(BandcampAccountRow, account_id)
        return mappers.account_from(row) if row else None

    async def get_account_by_host(self, host: str) -> BandcampAccount | None:
        statement = (
            select(BandcampAccountRow)
            .where(BandcampAccountRow.host == host)
            # A host can move to another account: the latest fetch knows who holds it.
            .order_by(
                BandcampAccountRow.is_stub,
                BandcampAccountRow.fetched_at.desc().nulls_last(),
                BandcampAccountRow.id,
            )
            .limit(1)
        )
        row = (await self._session.scalars(statement)).first()
        return mappers.account_from(row) if row else None

    async def get_release(
        self, item_type: BandcampItemType, release_id: int
    ) -> BandcampRelease | None:
        row = await self._session.get(BandcampReleaseRow, (item_type.value, release_id))
        if row is None:
            return None
        tracks = (
            await self._session.scalars(
                select(BandcampTrackRow)
                .where(
                    BandcampTrackRow.item_type == item_type.value,
                    BandcampTrackRow.release_id == release_id,
                )
                .order_by(BandcampTrackRow.sequence)
            )
        ).all()
        tags = (
            await self._session.scalars(
                select(BandcampReleaseTagRow)
                .where(
                    BandcampReleaseTagRow.item_type == item_type.value,
                    BandcampReleaseTagRow.release_id == release_id,
                )
                .order_by(BandcampReleaseTagRow.position)
            )
        ).all()
        return mappers.release_from(row, list(tracks), list(tags))


def _stub(entity_id: int, **columns: object) -> dict[str, Any]:
    """Build a placeholder row. Empty values are dropped so they never overwrite a known one."""
    row: dict[str, Any] = {"id": entity_id, "is_stub": True, "fetched_at": None}
    row.update({k: v for k, v in columns.items() if v not in ("", None)})
    return row


def _release_stub(
    item_type: BandcampItemType,
    release_id: int,
    account_id: int,
    shown: BandcampRelease | ListedRelease,
) -> dict[str, Any]:
    row = _stub(release_id, title=shown.title, artist=shown.artist, url=shown.url)
    row["item_type"] = item_type.value
    row["account_id"] = account_id
    return row
