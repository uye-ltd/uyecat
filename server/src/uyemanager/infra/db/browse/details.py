"""One artist, label, release or track with everything that is shown of it."""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import replace
from typing import Any

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    TaskKind,
)
from uyemanager.domain.browse import (
    Edition,
    EditionLabelRef,
    EditionRecord,
    EntryFacts,
    LibraryRelation,
    LinkRecord,
    Named,
    RecordCredit,
    RecordTrack,
    ReleaseDetail,
    Stamp,
    TrackAppearance,
    TrackDetail,
    TrackSource,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    CreditRole,
    LinkStatus,
    ReleaseType,
    SourceKey,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampReleaseRow,
    BandcampTrackRow,
)
from uyemanager.infra.db.browse.collected import (
    followed_artist_ids,
)
from uyemanager.infra.db.browse.common import (
    ENTRIES,
    LINKS,
    as_text,
    live,
    members,
    named,
    stamps,
)
from uyemanager.infra.db.browse.lists import (
    release_items,
    track_item,
    track_statement,
)
from uyemanager.infra.db.browse.provenance import (
    provenance,
)
from uyemanager.infra.db.browse.walks import (
    walk_of,
)
from uyemanager.infra.db.catalog.models import (
    CatalogGroupArtistRow,
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
    CatalogTrackFacetRow,
    CatalogTrackLinkRow,
    CatalogTrackReleaseItemRow,
    CatalogTrackReleaseRow,
    CatalogTrackRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsReleaseArtistRow,
    DiscogsReleaseTrackRow,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumExternalIdRow,
    AlbumTrackRow,
    ArtistExternalIdRow,
    ArtistRow,
    TrackArtistRow,
    TrackExternalIdRow,
    TrackRow,
)

# No work has more editions worth showing at once; the count says how many there are.
MAX_EDITIONS = 100
_APPEARANCES = 200


# -- links -------------------------------------------------------------------------------------


async def links(
    session: AsyncSession, kind: CatalogKind, ids: Collection[int]
) -> list[tuple[int, LinkRecord]]:
    """Return the links of entries, suggestions included, each with where it comes from."""
    if kind is CatalogKind.group:
        link: Any = CatalogGroupLinkRow
        column: Any = link.group_id
    else:
        link, column = LINKS[kind]
    rows = (
        await session.execute(
            select(
                column.label("entry_id"),
                link.source,
                link.source_key,
                link.method,
                link.confidence,
                link.status,
                link.matched_source,
                link.matched_key,
            )
            .where(column.in_(ids))
            .order_by(column, link.status == LinkStatus.pending, link.source, link.source_key)
        )
    ).all()
    keys = {SourceKey(CatalogSource(row.source), row.source_key) for row in rows}
    stored = await provenance(session, kind, keys)
    result = []
    for row in rows:
        key = SourceKey(CatalogSource(row.source), row.source_key)
        record = LinkRecord(
            kind=kind,
            key=key,
            method=row.method,
            # Stored as REAL; more digits would be noise.
            confidence=round(row.confidence, 2),
            status=row.status,
            matched=SourceKey(CatalogSource(row.matched_source), row.matched_key)
            if row.matched_source
            else None,
        )
        if found := stored.get(key):
            record = replace(
                record,
                name=found.name,
                url=found.url,
                fetched_at=found.fetched_at,
                first_seen_at=found.first_seen_at,
                tasks=found.tasks,
            )
        result.append((row.entry_id, record))
    return result


# -- artists and labels ------------------------------------------------------------------------


async def entry(session: AsyncSession, kind: CatalogKind, entry_id: int) -> EntryFacts | None:
    row = ENTRIES[kind]
    added_at = await session.scalar(select(row.added_at).where(row.id == entry_id))
    if added_at is None:
        return None
    found = [link for _, link in await links(session, kind, [entry_id])]
    walks = [
        await walk_of(session, kind, link) for link in found if link.status != LinkStatus.pending
    ]
    counts, appearances = await _release_counts(session, kind, entry_id)
    return EntryFacts(
        entry=(await named(session, kind, [entry_id]))[entry_id],
        added_at=added_at,
        release_counts=counts,
        appearances=appearances,
        library=await _relation(session, kind, entry_id),
        links=tuple(found),
        walks=tuple(walks),
    )


async def _release_counts(
    session: AsyncSession, kind: CatalogKind, entry_id: int
) -> tuple[dict[ReleaseType, int], int]:
    group, credit = CatalogGroupRow, CatalogGroupArtistRow
    if kind is CatalogKind.artist:
        statement = (
            select(credit.role, group.type, func.count())
            .join(group, group.id == credit.group_id)
            .where(credit.artist_id == entry_id)
            .group_by(credit.role, group.type)
        )
    else:
        label, release = CatalogReleaseLabelRow, CatalogReleaseRow
        groups = (
            select(release.group_id)
            .join(label, label.release_id == release.id)
            .where(label.label_id == entry_id)
        )
        statement = (
            select(literal(CreditRole.main, credit.role.type), group.type, func.count())
            .where(group.id.in_(groups))
            .group_by(group.type)
        )
    counts: dict[ReleaseType, int] = {}
    appearances = 0
    for role, release_type, count in await session.execute(statement):
        if role == CreditRole.main:
            counts[ReleaseType(release_type)] = count
        else:
            appearances += count
    return counts, appearances


async def _relation(session: AsyncSession, kind: CatalogKind, entry_id: int) -> LibraryRelation:
    """Count the saved albums and tracks an artist is credited on, or a label released."""
    albums = members(TaskKind.saved_albums, "album").subquery()
    tracks = members(TaskKind.saved_tracks, "track").subquery()
    link, column = LINKS[kind]
    if kind is CatalogKind.artist:
        ids = ArtistExternalIdRow
        internal = (
            select(ids.artist_id)
            .join(link, link.source_key == ids.external_id)
            .where(
                ids.source == DataSource.spotify,
                link.source == CatalogSource.spotify,
                column == entry_id,
                live(link),
            )
        )
        saved_albums = select(func.count(AlbumArtistRow.album_id.distinct())).where(
            AlbumArtistRow.artist_id.in_(internal),
            AlbumArtistRow.album_id.in_(select(albums.c.entity_id)),
        )
        saved_tracks = select(func.count(TrackArtistRow.track_id.distinct())).where(
            TrackArtistRow.artist_id.in_(internal),
            TrackArtistRow.track_id.in_(select(tracks.c.entity_id)),
        )
        followed = bool(
            await session.scalar(followed_artist_ids().where(column == entry_id).limit(1))
        )
    else:
        label, release = CatalogReleaseLabelRow, CatalogReleaseLinkRow
        ids_ = AlbumExternalIdRow
        internal = (
            select(ids_.album_id)
            .join(release, release.source_key == ids_.external_id)
            .join(label, label.release_id == release.release_id)
            .where(
                ids_.source == DataSource.spotify,
                release.source == CatalogSource.spotify,
                label.label_id == entry_id,
                live(release),
            )
        )
        saved_albums = (
            select(func.count()).where(albums.c.entity_id.in_(internal)).select_from(albums)
        )
        saved_tracks = select(func.count(AlbumTrackRow.track_id.distinct())).where(
            AlbumTrackRow.album_id.in_(internal),
            AlbumTrackRow.track_id.in_(select(tracks.c.entity_id)),
        )
        followed = False
    return LibraryRelation(
        followed=followed,
        saved_albums=await session.scalar(saved_albums) or 0,
        saved_tracks=await session.scalar(saved_tracks) or 0,
    )


# -- releases ----------------------------------------------------------------------------------


async def release(session: AsyncSession, group_id: int) -> ReleaseDetail | None:
    items = await release_items(session, [group_id]) if await _has_group(session, group_id) else []
    if not items:
        return None
    row = CatalogReleaseRow
    found = (
        (
            await session.execute(
                select(row)
                .where(row.group_id == group_id)
                .order_by(row.year.asc().nulls_last(), row.released, row.id)
                .limit(MAX_EDITIONS)
            )
        )
        .scalars()
        .all()
    )
    release_ids = [edition.id for edition in found]
    release_links = await links(session, CatalogKind.release, release_ids)
    group_links = await links(session, CatalogKind.group, [group_id])
    records = await _edition_records(session, release_links)
    labels = await _edition_labels(session, release_ids)
    origin = await stamps(session, CatalogKind.release, release_ids)
    editions = tuple(
        Edition(
            id=edition.id,
            title=edition.title,
            year=edition.year,
            released=edition.released,
            barcode=edition.barcode,
            country=edition.country,
            formats=tuple(edition.formats),
            popularity=edition.popularity,
            cover_url=edition.cover_url,
            buy_url=edition.buy_url,
            tags=tuple(edition.tags),
            added_at=edition.added_at,
            labels=tuple(labels.get(edition.id, ())),
            records=tuple(records.get(edition.id, ())),
            stamp=origin.get(edition.id, Stamp()),
        )
        for edition in found
    )
    credit = CatalogGroupArtistRow
    guests = (
        await session.execute(
            select(credit.artist_id, credit.name)
            .where(credit.group_id == group_id, credit.role == CreditRole.appearance.value)
            .order_by(credit.position)
            .limit(_APPEARANCES)
        )
    ).all()
    guest_origin = await stamps(
        session, CatalogKind.artist, {g.artist_id for g in guests if g.artist_id}
    )
    return ReleaseDetail(
        release=items[0],
        appearances=tuple(
            Named(g.artist_id, g.name, guest_origin.get(g.artist_id, Stamp())) for g in guests
        ),
        editions=editions,
        links=tuple(link for _, link in (*group_links, *release_links)),
    )


async def _has_group(session: AsyncSession, group_id: int) -> bool:
    row = CatalogGroupRow
    return await session.scalar(select(row.id).where(row.id == group_id)) is not None


async def _edition_labels(
    session: AsyncSession, release_ids: Sequence[int]
) -> dict[int, list[EditionLabelRef]]:
    label = CatalogReleaseLabelRow
    rows = (
        await session.execute(
            select(label.release_id, label.label_id, label.catno, label.source)
            .where(label.release_id.in_(release_ids))
            .order_by(label.release_id, label.position)
        )
    ).all()
    names = await named(session, CatalogKind.label, {row.label_id for row in rows})
    result: defaultdict[int, list[EditionLabelRef]] = defaultdict(list)
    for row in rows:
        result[row.release_id].append(
            EditionLabelRef(names[row.label_id], row.catno, CatalogSource(row.source))
        )
    return result


async def _edition_records(
    session: AsyncSession, release_links: Sequence[tuple[int, LinkRecord]]
) -> dict[int, list[EditionRecord]]:
    """Return what each source says is on the editions, one record per link that joins."""
    joined = [(i, link) for i, link in release_links if link.status != LinkStatus.pending]
    keys: defaultdict[CatalogSource, list[str]] = defaultdict(list)
    for _, link in joined:
        keys[link.key.source].append(link.key.key)
    tracks: dict[SourceKey, list[RecordTrack]] = {}
    tracks |= await _spotify_tracks(session, keys.get(CatalogSource.spotify, []))
    tracks |= await _bandcamp_tracks(session, keys.get(CatalogSource.bandcamp, []))
    discogs_ids = [int(key) for key in keys.get(CatalogSource.discogs, [])]
    tracks |= await _discogs_tracks(session, discogs_ids)
    credits_ = await _discogs_guests(session, discogs_ids)
    result: defaultdict[int, list[EditionRecord]] = defaultdict(list)
    for release_id, link in joined:
        result[release_id].append(
            EditionRecord(
                key=link.key,
                url=link.url,
                fetched_at=link.fetched_at,
                tracks=tuple(tracks.get(link.key, ())),
                credits=tuple(credits_.get(link.key, ())),
            )
        )
    return result


async def _track_ids(
    session: AsyncSession, source: CatalogSource, keys: Collection[str]
) -> dict[str, int]:
    link = CatalogTrackLinkRow
    if not keys:
        return {}
    found = await session.execute(
        select(link.source_key, link.track_id).where(
            link.source == source, link.source_key.in_(keys)
        )
    )
    return dict(found.tuples().all())


async def _spotify_tracks(
    session: AsyncSession, keys: list[str]
) -> dict[SourceKey, list[RecordTrack]]:
    if not keys:
        return {}
    album, listed, track, ids = AlbumExternalIdRow, AlbumTrackRow, TrackRow, TrackExternalIdRow
    rows = (
        await session.execute(
            select(
                album.external_id.label("album_key"),
                ids.external_id,
                track.id,
                track.name,
                track.duration_ms,
                track.isrc,
                listed.disc_number,
                listed.track_number,
            )
            .join(listed, listed.album_id == album.album_id)
            .join(track, track.id == listed.track_id)
            .join(ids, and_(ids.track_id == track.id, ids.source == DataSource.spotify))
            .where(album.source == DataSource.spotify, album.external_id.in_(keys))
            .order_by(album.external_id, listed.disc_number, listed.track_number, ids.external_id)
        )
    ).all()
    credits_ = (
        await session.execute(
            select(TrackArtistRow.track_id, ArtistRow.name, ArtistExternalIdRow.external_id)
            .join(ArtistRow, ArtistRow.id == TrackArtistRow.artist_id)
            .join(
                ArtistExternalIdRow,
                and_(
                    ArtistExternalIdRow.artist_id == ArtistRow.id,
                    ArtistExternalIdRow.source == DataSource.spotify,
                ),
            )
            .where(TrackArtistRow.track_id.in_({row.id for row in rows}))
            .order_by(TrackArtistRow.track_id, TrackArtistRow.position, ArtistRow.id)
        )
    ).all()
    link, column = LINKS[CatalogKind.artist]
    entries = dict(
        (
            await session.execute(
                select(link.source_key, column).where(
                    link.source == CatalogSource.spotify,
                    link.source_key.in_({c.external_id for c in credits_}),
                    live(link),
                )
            )
        )
        .tuples()
        .all()
    )
    artists: defaultdict[int, list[Named]] = defaultdict(list)
    for credit in credits_:
        artists[credit.track_id].append(Named(entries.get(credit.external_id), credit.name))
    recordings = await _track_ids(session, CatalogSource.spotify, [r.external_id for r in rows])
    result: defaultdict[SourceKey, list[RecordTrack]] = defaultdict(list)
    for row in rows:
        listing = result[SourceKey(CatalogSource.spotify, row.album_key)]
        listing.append(
            RecordTrack(
                position=len(listing) + 1,
                number=f"{row.disc_number}-{row.track_number}",
                title=row.name,
                duration_ms=row.duration_ms or None,
                isrc=row.isrc,
                artists=tuple(artists.get(row.id, ())),
                track_id=recordings.get(row.external_id),
            )
        )
    return result


async def _bandcamp_tracks(
    session: AsyncSession, keys: list[str]
) -> dict[SourceKey, list[RecordTrack]]:
    if not keys:
        return {}
    track = BandcampTrackRow
    items = [(key.partition(":")[0], int(key.partition(":")[2])) for key in keys]
    rows = (
        (
            await session.execute(
                select(track)
                .where(or_(*(and_(track.item_type == t, track.release_id == i) for t, i in items)))
                .order_by(track.item_type, track.release_id, track.sequence)
            )
        )
        .scalars()
        .all()
    )
    # As `catalog/tracks.py` names the source tracks.
    names = {
        row: f"track:{row.track_id}" if row.track_id else f"album:{row.release_id}:{row.sequence}"
        for row in rows
    }
    recordings = await _track_ids(session, CatalogSource.bandcamp, list(names.values()))
    result: defaultdict[SourceKey, list[RecordTrack]] = defaultdict(list)
    for row in rows:
        listing = result[SourceKey(CatalogSource.bandcamp, f"{row.item_type}:{row.release_id}")]
        listing.append(
            RecordTrack(
                position=len(listing) + 1,
                number=str(row.number or len(listing) + 1),
                title=row.title,
                duration_ms=row.duration_seconds * 1000 if row.duration_seconds else None,
                isrc=row.isrc or None,
                artists=(Named(None, row.artist),) if row.artist else (),
                track_id=recordings.get(names[row]),
            )
        )
    return result


async def _discogs_tracks(
    session: AsyncSession, release_ids: list[int]
) -> dict[SourceKey, list[RecordTrack]]:
    track = DiscogsReleaseTrackRow
    if not release_ids:
        return {}
    rows = await session.execute(
        select(track.release_id, track.position, track.title, track.duration_seconds)
        .where(track.release_id.in_(release_ids), track.type == "track")
        .order_by(track.release_id, track.sequence)
    )
    result: defaultdict[SourceKey, list[RecordTrack]] = defaultdict(list)
    for release_id, number, title, seconds in rows:
        listing = result[SourceKey(CatalogSource.discogs, str(release_id))]
        listing.append(
            RecordTrack(
                position=len(listing) + 1,
                number=number,
                title=title,
                duration_ms=seconds * 1000 if seconds else None,
            )
        )
    return result


async def _discogs_guests(
    session: AsyncSession, release_ids: list[int]
) -> dict[SourceKey, list[RecordCredit]]:
    credit = DiscogsReleaseArtistRow
    if not release_ids:
        return {}
    rows = await session.execute(
        select(credit.release_id, credit.name, credit.role, credit.tracks)
        .where(credit.release_id.in_(release_ids), credit.is_extra)
        .order_by(credit.release_id, credit.position)
    )
    result: defaultdict[SourceKey, list[RecordCredit]] = defaultdict(list)
    for release_id, name, role, tracks in rows:
        result[SourceKey(CatalogSource.discogs, str(release_id))].append(
            RecordCredit(name, role, tracks)
        )
    return result


# -- tracks ------------------------------------------------------------------------------------


async def track(session: AsyncSession, track_id: int) -> TrackDetail | None:
    row = (
        await session.execute(track_statement().where(CatalogTrackRow.id == track_id))
    ).one_or_none()
    if row is None:
        return None
    facets = (
        await session.execute(
            select(CatalogTrackRow.tags, CatalogTrackRow.label_keys).where(
                CatalogTrackRow.id == track_id
            )
        )
    ).one()
    facet = CatalogTrackFacetRow
    names = {
        (kind, key): name
        for kind, key, name in await session.execute(
            select(facet.kind, facet.key, facet.name).where(
                or_(
                    and_(facet.kind == "tag", facet.key.in_(facets.tags)),
                    and_(facet.kind == "label", facet.key.in_(facets.label_keys)),
                )
            )
        )
    }
    sources = await _track_sources(session, track_id)
    appearances = await _track_appearances(session, track_id)
    return TrackDetail(
        track=track_item(row),
        artist_entries=await _track_artists(session, sources, appearances),
        tags=tuple(names.get(("tag", key), key) for key in facets.tags),
        labels=tuple(names.get(("label", key), key) for key in facets.label_keys),
        sources=sources,
        appearances=appearances,
    )


async def _track_sources(session: AsyncSession, track_id: int) -> tuple[TrackSource, ...]:
    link = CatalogTrackLinkRow
    rows = (
        await session.execute(
            select(link.source, link.source_key, link.method)
            .where(link.track_id == track_id)
            .order_by(link.source, link.source_key)
        )
    ).all()
    spotify = [r.source_key for r in rows if r.source == CatalogSource.spotify]
    ids, stored = TrackExternalIdRow, TrackRow
    pages: dict[tuple[str, str], tuple[str | None, Any]] = {
        (CatalogSource.spotify, key): (url or f"https://open.spotify.com/track/{key}", at)
        for key, url, at in await session.execute(
            select(ids.external_id, ids.external_url, stored.fetched_at)
            .join(stored, stored.id == ids.track_id)
            .where(ids.source == DataSource.spotify, ids.external_id.in_(spotify))
        )
    }
    release, item = BandcampReleaseRow, CatalogTrackReleaseItemRow
    bandcamp = await session.execute(
        select(item.track_key, release.url, release.fetched_at)
        .join(release, item.release_key == release.item_type + ":" + as_text(release.id))
        .where(item.track_id == track_id, item.source == CatalogSource.bandcamp)
    )
    for key, url, at in bandcamp:
        pages[CatalogSource.bandcamp, key] = (url or None, at)
    return tuple(
        TrackSource(
            SourceKey(CatalogSource(r.source), r.source_key),
            r.method,
            *pages.get((r.source, r.source_key), (None, None)),
        )
        for r in rows
    )


async def _track_appearances(session: AsyncSession, track_id: int) -> tuple[TrackAppearance, ...]:
    item, release = CatalogTrackReleaseItemRow, CatalogTrackReleaseRow
    rows = await session.execute(
        select(
            release,
            item.position,
            item.disc_number,
            item.track_number,
        )
        .join(item, and_(item.source == release.source, item.release_key == release.source_key))
        .where(item.track_id == track_id)
        .order_by(release.released.asc().nulls_last(), release.source, release.source_key)
        .limit(_APPEARANCES)
    )
    return tuple(
        TrackAppearance(
            source=CatalogSource(found.source),
            release_key=found.source_key,
            release_id=found.release_id,
            group_id=found.group_id,
            title=found.title,
            type=ReleaseType(found.type),
            released=found.released,
            position=position,
            disc_number=disc,
            track_number=number,
            cover_url=found.cover_url,
            url=found.url,
        )
        for found, position, disc, number in rows
    )


async def _track_artists(
    session: AsyncSession,
    sources: Sequence[TrackSource],
    appearances: Sequence[TrackAppearance],
) -> tuple[Named, ...]:
    """Return the catalog artists credited on the recording, in credit order.

    Bandcamp credits a text, so there it is the artists of the releases that list it.
    """
    spotify = [s.key.key for s in sources if s.key.source is CatalogSource.spotify]
    link, column = LINKS[CatalogKind.artist]
    ids, artist_ids = TrackExternalIdRow, ArtistExternalIdRow
    found = list(
        await session.scalars(
            select(column)
            .select_from(ids)
            .join(TrackArtistRow, TrackArtistRow.track_id == ids.track_id)
            .join(
                artist_ids,
                and_(
                    artist_ids.artist_id == TrackArtistRow.artist_id,
                    artist_ids.source == DataSource.spotify,
                ),
            )
            .join(
                link,
                and_(
                    link.source == CatalogSource.spotify,
                    link.source_key == artist_ids.external_id,
                    live(link),
                ),
            )
            .where(ids.source == DataSource.spotify, ids.external_id.in_(spotify))
            .order_by(TrackArtistRow.position)
        )
    )
    if not found:
        credit = CatalogGroupArtistRow
        found = list(
            await session.scalars(
                select(credit.artist_id)
                .where(
                    credit.group_id.in_([a.group_id for a in appearances]),
                    credit.role == CreditRole.main.value,
                    credit.artist_id.is_not(None),
                )
                .order_by(credit.group_id, credit.position)
            )
        )
    ordered = list(dict.fromkeys(found))
    names = await named(session, CatalogKind.artist, ordered)
    return tuple(names[entry_id] for entry_id in ordered if entry_id in names)
