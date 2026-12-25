"""Provenance for Discogs and Bandcamp: the counterparts of ``TaskScopedCatalogRepository``.

Each wraps its repository port and links what is written to the task that wrote it, at the
weakest role the call justifies: what a listing shows is a ``member``, anything merely named by
something else is ``discovered``. Only a use case knows more (the target, and that a release it
fetches was listed) and says so itself. A stored role never gets weaker.

Delegation is written out rather than proxied, so that mypy catches a port method forgotten here.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime
from uuid import UUID

from uyecat.domain.bandcamp import (
    BandcampAccount,
    BandcampAccountStatus,
    BandcampEntityType,
    BandcampItemType,
    BandcampRawPayload,
    BandcampRelease,
)
from uyecat.domain.bandcamp import ListedRelease as BandcampListedRelease
from uyecat.domain.bandcamp import SyncState as BandcampSyncState
from uyecat.domain.bandcamp_ports import BandcampRepository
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
    SyncState,
)
from uyecat.domain.discogs_ports import DiscogsRepository
from uyecat.domain.models import SourceEntityLink, TaskEntityRole
from uyecat.domain.ports import SourceProvenance


def discogs_links(
    entity_type: DiscogsEntityType,
    ids: Iterable[int | None],
    role: TaskEntityRole = TaskEntityRole.discovered,
) -> list[SourceEntityLink]:
    """Discogs writes 0, or nothing, for a credit that points at no entity; those are left out."""
    return [SourceEntityLink(entity_type, entity_id, role) for entity_id in ids if entity_id]


def discogs_target(target_type: DiscogsTarget, target_id: int) -> list[SourceEntityLink]:
    return discogs_links(
        DiscogsEntityType(target_type.value), [target_id], role=TaskEntityRole.target
    )


class TaskScopedDiscogsRepository:
    def __init__(
        self, inner: DiscogsRepository, task_id: UUID, provenance: SourceProvenance
    ) -> None:
        self._inner = inner
        self._task_id = task_id
        self._provenance = provenance

    async def _link(self, links: Sequence[SourceEntityLink]) -> None:
        await self._provenance.link_entities(self._task_id, links)

    async def upsert_artists(self, artists: Sequence[DiscogsArtist]) -> None:
        await self._inner.upsert_artists(artists)
        await self._link(discogs_links(DiscogsEntityType.artist, (a.id for a in artists)))

    async def upsert_labels(self, labels: Sequence[DiscogsLabel]) -> None:
        await self._inner.upsert_labels(labels)
        ids = [i for label in labels for i in (label.id, label.parent_label_id)]
        await self._link(discogs_links(DiscogsEntityType.label, ids))

    async def upsert_masters(self, masters: Sequence[DiscogsMaster]) -> None:
        await self._inner.upsert_masters(masters)
        await self._link(discogs_links(DiscogsEntityType.master, (m.id for m in masters)))

    async def upsert_release(self, release: DiscogsRelease) -> None:
        await self._inner.upsert_release(release)
        await self._link(
            [
                *discogs_links(DiscogsEntityType.release, [release.id]),
                *discogs_links(DiscogsEntityType.master, [release.master_id]),
                *discogs_links(DiscogsEntityType.artist, (a.artist_id for a in release.artists)),
                *discogs_links(DiscogsEntityType.label, (lb.label_id for lb in release.labels)),
            ]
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
        await self._inner.record_listing_page(
            target_type, target_id, releases, page=page, total_pages=total_pages, masters=masters
        )
        await self._link_listed(releases, [m.id for m in masters])

    async def record_master_versions_page(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        master_id: int,
        page: ListingPage,
        *,
        role: str = "",
    ) -> None:
        await self._inner.record_master_versions_page(
            target_type, target_id, master_id, page, role=role
        )
        await self._link_listed(page.releases, [master_id])

    async def link_known_editions(self, target_type: DiscogsTarget, target_id: int) -> list[int]:
        added = await self._inner.link_known_editions(target_type, target_id)
        await self._link(
            discogs_links(DiscogsEntityType.release, added, role=TaskEntityRole.member)
        )
        return added

    async def _link_listed(self, releases: Sequence[ListedRelease], masters: list[int]) -> None:
        member = TaskEntityRole.member
        await self._link(
            [
                *discogs_links(DiscogsEntityType.release, (r.id for r in releases), member),
                *discogs_links(DiscogsEntityType.master, masters),
                *discogs_links(DiscogsEntityType.master, (r.master_id for r in releases)),
            ]
        )

    async def mark_gone(self, entity_type: DiscogsEntityType, entity_id: int) -> None:
        await self._inner.mark_gone(entity_type, entity_id)
        await self._link(discogs_links(entity_type, [entity_id]))

    # --- plain delegation ---------------------------------------------------

    async def pending_masters(
        self, target_type: DiscogsTarget, target_id: int, *, limit: int | None = None
    ) -> list[PendingMaster]:
        return await self._inner.pending_masters(target_type, target_id, limit=limit)

    async def unfetched_release_ids(
        self,
        target_type: DiscogsTarget,
        target_id: int,
        *,
        after_id: int = 0,
        limit: int | None = None,
    ) -> list[int]:
        return await self._inner.unfetched_release_ids(
            target_type, target_id, after_id=after_id, limit=limit
        )

    async def get_sync_state(self, target_type: DiscogsTarget, target_id: int) -> SyncState | None:
        return await self._inner.get_sync_state(target_type, target_id)

    async def reset_sync_state(self, target_type: DiscogsTarget, target_id: int) -> None:
        await self._inner.reset_sync_state(target_type, target_id)

    async def refresh_listing(self, target_type: DiscogsTarget, target_id: int) -> None:
        await self._inner.refresh_listing(target_type, target_id)

    async def upsert_raw_payloads(self, payloads: Sequence[DiscogsRawPayload]) -> None:
        await self._inner.upsert_raw_payloads(payloads)

    async def max_raw_payload_id(self) -> int:
        return await self._inner.max_raw_payload_id()

    async def raw_payload_page(
        self, *, after_id: int, through_id: int, limit: int
    ) -> list[DiscogsRawPayload]:
        return await self._inner.raw_payload_page(
            after_id=after_id, through_id=through_id, limit=limit
        )

    async def fetched_at(self, entity_type: DiscogsEntityType, entity_id: int) -> datetime | None:
        return await self._inner.fetched_at(entity_type, entity_id)

    async def get_artist(self, artist_id: int) -> DiscogsArtist | None:
        return await self._inner.get_artist(artist_id)

    async def get_label(self, label_id: int) -> DiscogsLabel | None:
        return await self._inner.get_label(label_id)

    async def get_master(self, master_id: int) -> DiscogsMaster | None:
        return await self._inner.get_master(master_id)

    async def get_release(self, release_id: int) -> DiscogsRelease | None:
        return await self._inner.get_release(release_id)


def bandcamp_release(
    item_type: BandcampItemType, release_id: int, role: TaskEntityRole = TaskEntityRole.discovered
) -> SourceEntityLink:
    """Albums and tracks are separate id spaces, so the type of a release is part of its link."""
    return SourceEntityLink(BandcampEntityType(item_type.value), release_id, role)


def bandcamp_account(
    account_id: int, role: TaskEntityRole = TaskEntityRole.discovered
) -> SourceEntityLink:
    return SourceEntityLink(BandcampEntityType.account, account_id, role)


class TaskScopedBandcampRepository:
    """``track`` links are releases of that type; the tracks of an album are not linked."""

    def __init__(
        self, inner: BandcampRepository, task_id: UUID, provenance: SourceProvenance
    ) -> None:
        self._inner = inner
        self._task_id = task_id
        self._provenance = provenance

    async def _link(self, links: Sequence[SourceEntityLink]) -> None:
        await self._provenance.link_entities(self._task_id, links)

    async def upsert_accounts(self, accounts: Sequence[BandcampAccount]) -> None:
        await self._inner.upsert_accounts(accounts)
        await self._link([bandcamp_account(account.id) for account in accounts])

    async def upsert_release(self, release: BandcampRelease) -> None:
        await self._inner.upsert_release(release)
        await self._link(
            [
                bandcamp_release(release.item_type, release.id),
                bandcamp_account(release.account_id),
            ]
        )

    async def record_listing_page(
        self,
        account_id: int,
        releases: Sequence[BandcampListedRelease],
        *,
        page: int,
        total_pages: int | None,
        has_more: bool,
    ) -> None:
        await self._inner.record_listing_page(
            account_id, releases, page=page, total_pages=total_pages, has_more=has_more
        )
        await self._link(
            [
                *(bandcamp_release(r.item_type, r.id, TaskEntityRole.member) for r in releases),
                *(bandcamp_account(r.account_id) for r in releases if r.account_id),
            ]
        )

    async def mark_gone(self, item_type: BandcampItemType, release_id: int) -> None:
        await self._inner.mark_gone(item_type, release_id)
        await self._link([bandcamp_release(item_type, release_id)])

    async def mark_feature(self, item_type: BandcampItemType, release_id: int) -> None:
        await self._inner.mark_feature(item_type, release_id)
        await self._link([bandcamp_release(item_type, release_id)])

    # --- plain delegation ---------------------------------------------------

    async def unfetched_releases(
        self,
        account_id: int,
        *,
        after: tuple[BandcampItemType, int] | None = None,
        limit: int | None = None,
    ) -> list[BandcampListedRelease]:
        return await self._inner.unfetched_releases(account_id, after=after, limit=limit)

    async def get_sync_state(self, account_id: int) -> BandcampSyncState | None:
        return await self._inner.get_sync_state(account_id)

    async def reset_sync_state(self, account_id: int) -> None:
        await self._inner.reset_sync_state(account_id)

    async def refresh_listing(self, account_id: int) -> None:
        await self._inner.refresh_listing(account_id)

    async def upsert_raw_payloads(self, payloads: Sequence[BandcampRawPayload]) -> None:
        await self._inner.upsert_raw_payloads(payloads)

    async def max_raw_payload_id(self) -> int:
        return await self._inner.max_raw_payload_id()

    async def raw_payload_page(
        self, *, after_id: int, through_id: int, limit: int
    ) -> list[BandcampRawPayload]:
        return await self._inner.raw_payload_page(
            after_id=after_id, through_id=through_id, limit=limit
        )

    async def get_account(self, account_id: int) -> BandcampAccount | None:
        return await self._inner.get_account(account_id)

    async def get_account_by_host(self, host: str) -> BandcampAccount | None:
        return await self._inner.get_account_by_host(host)

    async def get_release(
        self, item_type: BandcampItemType, release_id: int
    ) -> BandcampRelease | None:
        return await self._inner.get_release(item_type, release_id)

    async def account_statuses(self) -> list[BandcampAccountStatus]:
        return await self._inner.account_statuses()
