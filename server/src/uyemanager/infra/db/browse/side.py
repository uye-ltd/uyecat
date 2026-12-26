"""One side of a suggested match, described by the entry its record belongs to.

Each kind takes a handful of queries bounded by what the entry has, never by the catalog.
"""

from collections.abc import Collection, Iterable
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.browse import (
    Edition,
    MatchSide,
    SideRelease,
    SideTrack,
    Stamp,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CreditRole,
    ReleaseType,
    SourceKey,
)
from uyemanager.infra.db.browse import (
    details,
)
from uyemanager.infra.db.browse.common import (
    ENTRIES,
    LINKS,
    live,
    stamps,
)
from uyemanager.infra.db.browse.lists import (
    year_key,
)
from uyemanager.infra.db.catalog.models import (
    CatalogGroupArtistRow,
    CatalogGroupLinkRow,
    CatalogGroupRow,
    CatalogLabelRow,
    CatalogReleaseLabelRow,
    CatalogReleaseRow,
)

_SAMPLE = 8
_NAMES = 8
_TRACKS = 30
_MAIN = CreditRole.main.value


async def side(session: AsyncSession, kind: CatalogKind, key: SourceKey) -> MatchSide | None:
    link: Any = CatalogGroupLinkRow if kind is CatalogKind.group else LINKS[kind][0]
    column: Any = link.group_id if kind is CatalogKind.group else LINKS[kind][1]
    entry_id: int | None = await session.scalar(
        select(column).where(link.source == key.source, link.source_key == key.key, live(link))
    )
    if entry_id is None:
        return None
    if kind in (CatalogKind.artist, CatalogKind.label):
        return await _entry(session, kind, entry_id)
    return await _release(session, kind, key, entry_id)


def _groups_of(kind: CatalogKind, entry_id: int) -> Select[tuple[int]]:
    if kind is CatalogKind.artist:
        credit = CatalogGroupArtistRow
        return select(credit.group_id).where(credit.artist_id == entry_id, credit.role == _MAIN)
    label, release = CatalogReleaseLabelRow, CatalogReleaseRow
    return (
        select(release.group_id)
        .join(label, label.release_id == release.id)
        .where(label.label_id == entry_id)
    )


async def _entry(session: AsyncSession, kind: CatalogKind, entry_id: int) -> MatchSide:
    row = ENTRIES[kind]
    name: str = await session.scalar(select(row.name).where(row.id == entry_id)) or ""
    group, release, credit = CatalogGroupRow, CatalogReleaseRow, CatalogGroupArtistRow
    groups = _groups_of(kind, entry_id)
    total = await session.scalar(
        select(func.count()).select_from(group).where(group.id.in_(groups))
    )
    found = (
        await session.execute(
            select(group.id, group.title, group.type, group.year)
            .where(group.id.in_(groups))
            .order_by(year_key().desc(), group.id)
            .limit(_SAMPLE)
        )
    ).all()
    artists = await _credits(session, [each.id for each in found])
    countries = await _most(
        session,
        release.country,
        select(release.country).where(release.group_id.in_(groups), release.country != ""),
    )
    labels: tuple[str, ...] = ()
    credited_artists: tuple[str, ...] = ()
    if kind is CatalogKind.artist:
        label, names = CatalogReleaseLabelRow, CatalogLabelRow
        labelled = (
            select(names.name)
            .select_from(label)
            .join(release, release.id == label.release_id)
            .join(names, names.id == label.label_id)
            .where(release.group_id.in_(groups))
        )
        labels = await _most(session, names.name, labelled)
    else:
        credited = select(credit.name).where(credit.group_id.in_(groups), credit.role == _MAIN)
        credited_artists = await _most(session, credit.name, credited)
    origin = await stamps(session, kind, [entry_id])
    return MatchSide(
        entry_id=entry_id,
        name=name,
        stamp=origin.get(entry_id, Stamp()),
        releases=total or 0,
        sample=tuple(
            SideRelease(
                each.id,
                each.title,
                ReleaseType(each.type),
                each.year,
                artists.get(each.id, ""),
            )
            for each in found
        ),
        countries=countries,
        labels=labels,
        artists=credited_artists,
    )


async def _most(
    session: AsyncSession,
    column: Any,  # noqa: ANN401
    statement: Select[Any],
) -> tuple[str, ...]:
    """Return the commonest values of *column* among the rows of *statement*."""
    by_use: ColumnElement[int] = func.count()
    rows = await session.scalars(
        statement.group_by(column).order_by(by_use.desc(), column).limit(_NAMES)
    )
    return tuple(rows)


async def _credits(session: AsyncSession, group_ids: Collection[int]) -> dict[int, str]:
    credit = CatalogGroupArtistRow
    rows = await session.execute(
        select(credit.group_id, credit.name)
        .where(credit.group_id.in_(group_ids), credit.role == _MAIN)
        .order_by(credit.group_id, credit.position)
    )
    names: dict[int, list[str]] = {}
    for found in rows:
        names.setdefault(found.group_id, []).append(found.name)
    return {group_id: ", ".join(each) for group_id, each in names.items()}


async def _release(
    session: AsyncSession, kind: CatalogKind, key: SourceKey, entry_id: int
) -> MatchSide | None:
    """Describe a release as a work, or of kind ``release`` one edition of it."""
    release = CatalogReleaseRow
    group_id = entry_id
    if kind is CatalogKind.release:
        found = await session.scalar(select(release.group_id).where(release.id == entry_id))
        if found is None:
            return None
        group_id = found
    detail = await details.release(session, group_id)
    if detail is None:
        return None
    editions = [
        edition
        for edition in detail.editions
        if kind is CatalogKind.group or edition.id == entry_id
    ]
    item = detail.release
    one = editions[0] if kind is CatalogKind.release and editions else None
    return MatchSide(
        entry_id=entry_id,
        name=one.title if one else item.title,
        stamp=one.stamp if one else item.stamp,
        artists=tuple(artist.name for artist in item.artists),
        labels=_each(
            f"{label.label.name} {label.catno}".strip()
            for edition in editions
            for label in edition.labels
        ),
        countries=_each(edition.country for edition in editions),
        formats=_each(format_ for edition in editions for format_ in edition.formats),
        barcodes=_each(edition.barcode for edition in editions),
        type=item.type,
        year=one.year if one else item.year,
        editions=len(editions) if one else item.editions,
        tracks=_tracks(editions, key),
    )


def _each(values: Iterable[str | None]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))[:_NAMES]


def _tracks(editions: list[Edition], key: SourceKey) -> tuple[SideTrack, ...]:
    """Return the tracks as the record lists them, or else as its source lists any edition."""
    records = [record for edition in editions for record in edition.records]
    own = [record for record in records if record.key == key and record.tracks]
    alike = [record for record in records if record.key.source is key.source and record.tracks]
    chosen = next(iter(own or alike), None)
    if chosen is None:
        return ()
    return tuple(
        SideTrack(track.number, track.title, track.duration_ms) for track in chosen.tracks[:_TRACKS]
    )
