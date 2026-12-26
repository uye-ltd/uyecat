"""What each source record is called, when it was fetched, and which runs saw it."""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    EntityType,
)
from uyemanager.domain.browse import (
    TaskMention,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    SourceKey,
)
from uyemanager.domain.source_keys import (
    source_url,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
    BandcampReleaseRow,
    BandcampTaskEntityRow,
)
from uyemanager.infra.db.browse.common import (
    discogs_dates,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsArtistRow,
    DiscogsLabelRow,
    DiscogsMasterRow,
    DiscogsReleaseRow,
    DiscogsTaskEntityRow,
)
from uyemanager.infra.db.models import (
    AlbumExternalIdRow,
    AlbumRow,
    ArtistExternalIdRow,
    ArtistRow,
    TaskEntityRow,
    TaskRow,
)

# The runs shown with a record, the newest first. A much credited artist has been seen by many.
_RUNS = 5


@dataclass(frozen=True, slots=True)
class Provenance:
    name: str = ""
    url: str | None = None
    fetched_at: datetime | None = None
    first_seen_at: datetime | None = None
    tasks: tuple[TaskMention, ...] = ()


@dataclass(frozen=True, slots=True)
class _Stored:
    """A record found, and the ``(entity_type, entity_id)`` the runs know it by."""

    name: str
    url: str | None
    fetched_at: datetime | None
    entity: tuple[str, int] | None


async def provenance(
    session: AsyncSession, kind: CatalogKind, keys: Collection[SourceKey]
) -> dict[SourceKey, Provenance]:
    by_source: defaultdict[CatalogSource, list[str]] = defaultdict(list)
    for key in keys:
        by_source[key.source].append(key.key)
    result: dict[SourceKey, Provenance] = {}
    for source, texts in by_source.items():
        if source is CatalogSource.spotify:
            stored = await _spotify(session, kind, texts)
            history = await _spotify_runs(session, [s.entity for s in stored.values() if s.entity])
        elif source is CatalogSource.discogs:
            stored = await _discogs(session, kind, texts)
            history = await _runs(
                session, DiscogsTaskEntityRow, [s.entity for s in stored.values() if s.entity]
            )
        else:
            stored = await _bandcamp(session, kind, texts)
            history = await _runs(
                session, BandcampTaskEntityRow, [s.entity for s in stored.values() if s.entity]
            )
        for text, record in stored.items():
            first_seen, tasks = (
                history.get(record.entity, (None, ())) if record.entity else (None, ())
            )
            result[SourceKey(source, text)] = Provenance(
                record.name, record.url, record.fetched_at, first_seen, tasks
            )
    return result


async def _spotify(session: AsyncSession, kind: CatalogKind, keys: list[str]) -> dict[str, _Stored]:
    if kind is CatalogKind.label:
        # Only a text on albums: there is no record of the label itself.
        return {key: _Stored(key, None, None, None) for key in keys}
    artist = kind is CatalogKind.artist
    ids: Any = ArtistExternalIdRow if artist else AlbumExternalIdRow
    row: Any = ArtistRow if artist else AlbumRow
    entity = EntityType.artist if artist else EntityType.album
    found = await session.execute(
        select(ids.external_id, ids.external_url, row.id, row.name, row.fetched_at)
        .join(row, row.id == (ids.artist_id if artist else ids.album_id))
        .where(ids.source == DataSource.spotify, ids.external_id.in_(keys))
    )
    return {
        key: _Stored(
            name,
            url or source_url(kind, SourceKey(CatalogSource.spotify, key)),
            fetched_at,
            (entity.value, internal),
        )
        for key, url, internal, name, fetched_at in found
    }


async def _discogs(session: AsyncSession, kind: CatalogKind, keys: list[str]) -> dict[str, _Stored]:
    def page(key: str) -> str | None:
        return source_url(kind, SourceKey(CatalogSource.discogs, key))

    if kind is CatalogKind.group:
        return await _discogs_works(session, keys)
    numbers = [int(key) for key in keys]
    row: Any = {
        CatalogKind.artist: DiscogsArtistRow,
        CatalogKind.label: DiscogsLabelRow,
        CatalogKind.release: DiscogsReleaseRow,
    }[kind]
    name = row.title if kind is CatalogKind.release else row.name
    found = await session.execute(select(row.id, name).where(row.id.in_(numbers)))
    dates = await discogs_dates(session, kind, numbers)
    return {
        str(entry_id): _Stored(
            text, page(str(entry_id)), dates.get(entry_id), (kind.value, entry_id)
        )
        for entry_id, text in found
    }


async def _discogs_works(session: AsyncSession, keys: list[str]) -> dict[str, _Stored]:
    """Read masters and releases without one. A master only listed is dated by its editions."""
    wanted: defaultdict[str, list[int]] = defaultdict(list)
    for key in keys:
        form, _, number = key.partition(":")
        wanted[form].append(int(number))
    master, release = DiscogsMasterRow, DiscogsReleaseRow
    fetched = func.coalesce(
        master.fetched_at,
        select(func.min(release.fetched_at))
        .where(release.master_id == master.id)
        .scalar_subquery(),
    )
    masters = await session.execute(
        select(master.id, master.title, fetched).where(master.id.in_(wanted["master"]))
    )
    releases = await session.execute(
        select(release.id, release.title, release.fetched_at).where(
            release.id.in_(wanted["release"])
        )
    )
    result: dict[str, _Stored] = {}
    for form, rows in (("master", masters), ("release", releases)):
        for entry_id, title, at in rows:
            key = f"{form}:{entry_id}"
            url = source_url(CatalogKind.group, SourceKey(CatalogSource.discogs, key))
            result[key] = _Stored(title, url, at, (form, entry_id))
    return result


async def _bandcamp(
    session: AsyncSession, kind: CatalogKind, keys: list[str]
) -> dict[str, _Stored]:
    account = BandcampAccountRow
    if kind in (CatalogKind.artist, CatalogKind.label):
        # An artist is "account:credit", a label "account:ID" or "name:text".
        numbers = {}
        for key in keys:
            head, _, tail = key.partition(":")
            if kind is CatalogKind.artist:
                numbers[key] = (int(head), tail)
            elif head == "account":
                numbers[key] = (int(tail), "")
        found = {
            row.id: row
            for row in await session.execute(
                select(account.id, account.name, account.host, account.fetched_at).where(
                    account.id.in_([number for number, _ in numbers.values()])
                )
            )
        }
        result = {
            key: _Stored(key.partition(":")[2], None, None, None)
            for key in keys
            if key not in numbers
        }
        for key, (number, credit) in numbers.items():
            if row := found.get(number):
                url = f"https://{row.host}" if row.host else None
                result[key] = _Stored(credit or row.name, url, row.fetched_at, ("account", number))
        return result
    release = BandcampReleaseRow
    items = [(key.partition(":")[0], int(key.partition(":")[2])) for key in keys]
    rows = await session.execute(
        select(release.item_type, release.id, release.title, release.url, release.fetched_at).where(
            or_(*(and_(release.item_type == t, release.id == i) for t, i in items))
        )
    )
    return {
        f"{item_type}:{entry_id}": _Stored(title, url or None, at, (item_type, entry_id))
        for item_type, entry_id, title, url, at in rows
    }


async def _spotify_runs(
    session: AsyncSession, entities: list[tuple[str, int]]
) -> dict[tuple[str, int], tuple[datetime, tuple[TaskMention, ...]]]:
    return await _runs(
        session, TaskEntityRow, [(EntityType(kind), number) for kind, number in entities]
    )


async def _runs(
    session: AsyncSession, links: type[Any], entities: list[Any]
) -> dict[Any, tuple[datetime, tuple[TaskMention, ...]]]:
    """Return when each entity was first seen, and the newest runs that saw it."""
    if not entities:
        return {}
    wanted: defaultdict[Any, list[int]] = defaultdict(list)
    for entity_type, entity_id in entities:
        wanted[entity_type].append(entity_id)
    condition: ColumnElement[bool] = or_(
        *(and_(links.entity_type == kind, links.entity_id.in_(ids)) for kind, ids in wanted.items())
    )
    entity = (links.entity_type, links.entity_id)
    ranked = (
        select(
            *entity,
            links.task_id,
            links.role,
            links.first_seen_at,
            links.last_seen_at,
            func.min(links.first_seen_at).over(partition_by=entity).label("first_ever"),
            func.row_number()
            .over(partition_by=entity, order_by=(links.last_seen_at.desc(), links.task_id))
            .label("place"),
        )
        .where(condition)
        .subquery()
    )
    rows = await session.execute(
        select(ranked, TaskRow.kind)
        .join(TaskRow, TaskRow.id == ranked.c.task_id)
        .where(ranked.c.place <= _RUNS)
        .order_by(ranked.c.place)
    )
    found: dict[Any, tuple[datetime, list[TaskMention]]] = {}
    for row in rows:
        key = (str(getattr(row.entity_type, "value", row.entity_type)), row.entity_id)
        found.setdefault(key, (row.first_ever, []))[1].append(
            TaskMention(
                str(row.task_id),
                row.kind,
                str(getattr(row.role, "value", row.role)),
                row.first_seen_at,
                row.last_seen_at,
            )
        )
    return {key: (first, tuple(tasks)) for key, (first, tasks) in found.items()}
