"""How far each source record of one artist or label has been collected."""

from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.labels import (
    normalize_label,
)
from uyecat.domain.models import (
    DataSource,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyemanager.domain.browse import (
    LinkRecord,
    WalkFacts,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampListingRow,
    BandcampReleaseRow,
    BandcampSyncStateRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsMasterListingRow,
    DiscogsMasterRow,
    DiscogsReleaseArtistRow,
    DiscogsReleaseLabelRow,
    DiscogsReleaseListingRow,
    DiscogsReleaseRow,
    DiscogsSyncStateRow,
)
from uyemanager.infra.db.models import (
    ArtistAlbumRow,
    ArtistExternalIdRow,
    CatalogCompletionRow,
    TaskRow,
)


async def walk_of(session: AsyncSession, kind: CatalogKind, link: LinkRecord) -> WalkFacts:
    """Return what is stored about walking the record of a link that is not pending."""
    if link.key.source is CatalogSource.spotify:
        if kind is CatalogKind.label:
            return await _spotify_label(session, link)
        return await _spotify_artist(session, link)
    if link.key.source is CatalogSource.discogs:
        return await _discogs(session, kind, link)
    return await _bandcamp(session, kind, link)


async def _spotify_artist(session: AsyncSession, link: LinkRecord) -> WalkFacts:
    ids, done = ArtistExternalIdRow, CatalogCompletionRow
    internal = (
        select(ids.artist_id)
        .where(ids.source == DataSource.spotify, ids.external_id == link.key.key)
        .scalar_subquery()
    )
    completed = await session.scalar(
        select(func.max(done.completed_at)).where(done.artist_id == internal)
    )
    stored = await session.scalar(select(func.count()).where(ArtistAlbumRow.artist_id == internal))
    return WalkFacts(
        link.key,
        completed_at=completed,
        stored=stored or 0,
        subject=link.key.key,
        name=link.name,
        url=link.url,
    )


async def _spotify_label(session: AsyncSession, link: LinkRecord) -> WalkFacts:
    """Read the runs: a label is walked by searching its name, so only they say that it was."""
    runs = await session.execute(
        select(TaskRow.target, TaskRow.finished_at).where(
            TaskRow.source == TaskSource.spotify,
            TaskRow.kind == TaskKind.label,
            TaskRow.status == TaskStatus.succeeded,
        )
    )
    finished = [at for target, at in runs if normalize_label(target) == link.key.key and at]
    return WalkFacts(
        link.key,
        completed_at=max(finished, default=None),
        subject=link.key.key,
        name=link.name,
    )


async def _discogs(session: AsyncSession, kind: CatalogKind, link: LinkRecord) -> WalkFacts:
    number = int(link.key.key)
    state, listed, release = DiscogsSyncStateRow, DiscogsReleaseListingRow, DiscogsReleaseRow
    masters, master = DiscogsMasterListingRow, DiscogsMasterRow
    of_target = and_(listed.target_type == kind.value, listed.target_id == number)
    sync = (
        await session.execute(
            select(state.completed_at).where(
                state.target_type == kind.value, state.target_id == number
            )
        )
    ).one_or_none()
    total, missing = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(release.is_stub, release.gone_at.is_(None)),
            )
            .select_from(listed)
            .join(release, release.id == listed.release_id)
            .where(of_target)
        )
    ).one()
    unlisted = await session.scalar(
        select(func.count())
        .select_from(masters)
        .join(master, master.id == masters.master_id)
        .where(
            masters.target_type == kind.value,
            masters.target_id == number,
            master.versions_completed_at.is_(None),
            master.gone_at.is_(None),
        )
    )
    credit: Any = DiscogsReleaseArtistRow if kind is CatalogKind.artist else DiscogsReleaseLabelRow
    credited = credit.artist_id if kind is CatalogKind.artist else credit.label_id
    stored = await session.scalar(
        select(func.count(credit.release_id.distinct())).where(credited == number)
    )
    return WalkFacts(
        link.key,
        # A master whose editions are not listed yet is work left, though no release is missing.
        completed_at=sync.completed_at if sync and not unlisted else None,
        started=sync is not None,
        stored=stored or 0,
        listed=total if sync else None,
        missing=missing if sync else None,
        subject=link.key.key,
        name=link.name,
        url=link.url,
    )


async def _bandcamp(session: AsyncSession, kind: CatalogKind, link: LinkRecord) -> WalkFacts:
    """Say how far the account is read that an artist or label of Bandcamp is known from."""
    head, _, tail = link.key.key.partition(":")
    number = int(head) if kind is CatalogKind.artist else int(tail) if head == "account" else None
    if number is None:
        return WalkFacts(link.key, name=link.name, tracked=False)
    state, listed, release = BandcampSyncStateRow, BandcampListingRow, BandcampReleaseRow
    sync = (
        await session.execute(select(state.completed_at).where(state.account_id == number))
    ).one_or_none()
    total, missing = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(release.is_stub, release.gone_at.is_(None)),
            )
            .select_from(listed)
            .join(
                release,
                and_(release.item_type == listed.item_type, release.id == listed.release_id),
            )
            .where(listed.account_id == number)
        )
    ).one()
    stored = await session.scalar(
        select(func.count()).where(release.account_id == number, release.is_stub.is_(False))
    )
    account = await session.get(BandcampAccountRow, number)
    address = f"https://{account.host}" if account and account.host else None
    return WalkFacts(
        link.key,
        completed_at=sync.completed_at if sync else None,
        started=sync is not None,
        stored=stored or 0,
        listed=total if sync else None,
        missing=missing if sync else None,
        subject=address,
        name=link.name,
        url=address,
    )
