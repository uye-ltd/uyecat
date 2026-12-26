"""How far each source record of one artist or label has been collected."""

from collections import defaultdict
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, func, select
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
    SourceKey,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampListingRow,
    BandcampReleaseRow,
    BandcampSyncStateRow,
)
from uyemanager.infra.db.browse.common import (
    LINKS,
    live,
)
from uyemanager.infra.db.catalog.models import (
    CatalogGroupArtistRow,
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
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


async def links_of(
    session: AsyncSession, kind: CatalogKind, ids: Collection[int]
) -> list[tuple[int, LinkRecord]]:
    """Return the records of entries, without suggestions and without where they come from."""
    link, column = LINKS[kind]
    rows = await session.execute(
        select(column, link.source, link.source_key, link.method, link.confidence, link.status)
        .where(column.in_(ids), live(link))
        .order_by(column, link.source, link.source_key)
    )
    return [
        (
            entry_id,
            LinkRecord(
                kind=kind,
                key=SourceKey(CatalogSource(source), key),
                method=method,
                confidence=confidence,
                status=status,
            ),
        )
        for entry_id, source, key, method, confidence, status in rows
    ]


async def walks_of(
    session: AsyncSession, kind: CatalogKind, links: Sequence[LinkRecord]
) -> dict[SourceKey, WalkFacts]:
    """Return what is stored about walking the records of links that are not pending."""
    by_source: defaultdict[CatalogSource, list[LinkRecord]] = defaultdict(list)
    for link in links:
        by_source[link.key.source].append(link)
    found: list[WalkFacts] = []
    for source, records in by_source.items():
        if source is CatalogSource.spotify:
            reader = _spotify_labels if kind is CatalogKind.label else _spotify_artists
            found += await reader(session, records)
        elif source is CatalogSource.discogs:
            found += await _discogs(session, kind, records)
        else:
            found += await _bandcamp(session, kind, records)
    return {walk.key: walk for walk in found}


async def known_releases(
    session: AsyncSession, kind: CatalogKind, ids: Collection[int]
) -> dict[int, dict[CatalogSource, int]]:
    """Count, of each source, the releases of entries that the source has a record of."""
    release, link = CatalogReleaseRow, CatalogReleaseLinkRow
    credit: Any = CatalogGroupArtistRow if kind is CatalogKind.artist else CatalogReleaseLabelRow
    if kind is CatalogKind.artist:
        entry = credit.artist_id
        of = release.group_id == credit.group_id
    else:
        entry = credit.label_id
        of = release.id == credit.release_id
    rows = await session.execute(
        select(entry, link.source, func.count(release.group_id.distinct()))
        .join(release, of)
        .join(link, link.release_id == release.id)
        .where(entry.in_(ids), live(link))
        .group_by(entry, link.source)
    )
    found: defaultdict[int, dict[CatalogSource, int]] = defaultdict(dict)
    for entry_id, source, count in rows:
        found[entry_id][CatalogSource(source)] = count
    return found


async def _pairs(session: AsyncSession, statement: Select[Any]) -> dict[Any, Any]:
    return dict((await session.execute(statement)).tuples().all())


async def _spotify_artists(session: AsyncSession, links: list[LinkRecord]) -> list[WalkFacts]:
    ids, done = ArtistExternalIdRow, CatalogCompletionRow
    internal = await _pairs(
        session,
        select(ids.external_id, ids.artist_id).where(
            ids.source == DataSource.spotify,
            ids.external_id.in_([link.key.key for link in links]),
        ),
    )
    completed = await _pairs(
        session,
        select(done.artist_id, func.max(done.completed_at))
        .where(done.artist_id.in_(internal.values()))
        .group_by(done.artist_id),
    )
    stored = await _pairs(
        session,
        select(ArtistAlbumRow.artist_id, func.count())
        .where(ArtistAlbumRow.artist_id.in_(internal.values()))
        .group_by(ArtistAlbumRow.artist_id),
    )
    found = []
    for link in links:
        artist = internal.get(link.key.key)
        found.append(
            WalkFacts(
                link.key,
                completed_at=completed.get(artist),
                stored=stored.get(artist, 0),
                subject=link.key.key,
                name=link.name,
                url=link.url,
            )
        )
    return found


async def _spotify_labels(session: AsyncSession, links: list[LinkRecord]) -> list[WalkFacts]:
    """Read the runs: a label is walked by searching its name, so only they say that it was."""
    runs = await session.execute(
        select(TaskRow.target, TaskRow.finished_at).where(
            TaskRow.source == TaskSource.spotify,
            TaskRow.kind == TaskKind.label,
            TaskRow.status == TaskStatus.succeeded,
        )
    )
    finished: dict[str, datetime] = {}
    for target, at in runs:
        if at:
            label = normalize_label(target)
            finished[label] = max(at, finished.get(label, at))
    return [
        WalkFacts(
            link.key,
            completed_at=finished.get(link.key.key),
            subject=link.key.key,
            name=link.name,
        )
        for link in links
    ]


async def _discogs(
    session: AsyncSession, kind: CatalogKind, links: list[LinkRecord]
) -> list[WalkFacts]:
    numbers = [int(link.key.key) for link in links]
    state, listed, release = DiscogsSyncStateRow, DiscogsReleaseListingRow, DiscogsReleaseRow
    masters, master = DiscogsMasterListingRow, DiscogsMasterRow
    synced = await _pairs(
        session,
        select(state.target_id, state.completed_at).where(
            state.target_type == kind.value, state.target_id.in_(numbers)
        ),
    )
    listing = await session.execute(
        select(
            listed.target_id,
            func.count(),
            func.count().filter(release.is_stub, release.gone_at.is_(None)),
        )
        .join(release, release.id == listed.release_id)
        .where(listed.target_type == kind.value, listed.target_id.in_(numbers))
        .group_by(listed.target_id)
    )
    totals = {target: (total, missing) for target, total, missing in listing}
    unlisted = set(
        await session.scalars(
            select(masters.target_id)
            .join(master, master.id == masters.master_id)
            .where(
                masters.target_type == kind.value,
                masters.target_id.in_(numbers),
                master.versions_completed_at.is_(None),
                master.gone_at.is_(None),
            )
        )
    )
    credit: Any = DiscogsReleaseArtistRow if kind is CatalogKind.artist else DiscogsReleaseLabelRow
    credited = credit.artist_id if kind is CatalogKind.artist else credit.label_id
    stored = await _pairs(
        session,
        select(credited, func.count(credit.release_id.distinct()))
        .where(credited.in_(numbers))
        .group_by(credited),
    )
    found = []
    for link, number in zip(links, numbers, strict=True):
        begun = number in synced
        total, missing = totals.get(number, (0, 0))
        found.append(
            WalkFacts(
                link.key,
                # A master whose editions are not listed yet is work left, though no release is
                # missing.
                completed_at=None if number in unlisted else synced.get(number),
                started=begun,
                stored=stored.get(number, 0),
                listed=total if begun else None,
                missing=missing if begun else None,
                subject=link.key.key,
                name=link.name,
                url=link.url,
            )
        )
    return found


def _account_of(kind: CatalogKind, link: LinkRecord) -> int | None:
    """Return the account an artist or label of Bandcamp is known from, if it is from one."""
    head, _, tail = link.key.key.partition(":")
    if kind is CatalogKind.artist:
        return int(head)
    return int(tail) if head == "account" else None


async def _bandcamp(
    session: AsyncSession, kind: CatalogKind, links: list[LinkRecord]
) -> list[WalkFacts]:
    """Say how far the accounts are read that artists or labels of Bandcamp are known from."""
    accounts = {link.key: _account_of(kind, link) for link in links}
    numbers = [number for number in accounts.values() if number is not None]
    state, listed, release = BandcampSyncStateRow, BandcampListingRow, BandcampReleaseRow
    account = BandcampAccountRow
    synced = await _pairs(
        session,
        select(state.account_id, state.completed_at).where(state.account_id.in_(numbers)),
    )
    listing = await session.execute(
        select(
            listed.account_id,
            func.count(),
            func.count().filter(release.is_stub, release.gone_at.is_(None)),
        )
        .join(
            release,
            and_(release.item_type == listed.item_type, release.id == listed.release_id),
        )
        .where(listed.account_id.in_(numbers))
        .group_by(listed.account_id)
    )
    totals = {number: (total, missing) for number, total, missing in listing}
    stored = await _pairs(
        session,
        select(release.account_id, func.count())
        .where(release.account_id.in_(numbers), release.is_stub.is_(False))
        .group_by(release.account_id),
    )
    hosts = await _pairs(session, select(account.id, account.host).where(account.id.in_(numbers)))
    found = []
    for link in links:
        number = accounts[link.key]
        if number is None:
            found.append(WalkFacts(link.key, name=link.name, tracked=False))
            continue
        begun = number in synced
        total, missing = totals.get(number, (0, 0))
        address = f"https://{hosts[number]}" if hosts.get(number) else None
        found.append(
            WalkFacts(
                link.key,
                completed_at=synced.get(number),
                started=begun,
                stored=stored.get(number, 0),
                listed=total if begun else None,
                missing=missing if begun else None,
                subject=address,
                name=link.name,
                url=address,
            )
        )
    return found
