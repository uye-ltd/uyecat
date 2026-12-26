"""Reads and writes the user's data about one entry, and sums it up."""

from collections import defaultdict
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.curation import (
    CurationKind,
    KindCounts,
    Marks,
    OwnChange,
    OwnData,
    OwnSummary,
    TagCount,
    tag_key,
)
from uyemanager.infra.db.curation.links import (
    LINKS,
    entries_with,
)
from uyemanager.infra.db.curation.models import (
    CurationMarkRow,
    CurationTagRow,
)

type Record = tuple[str, str]


async def marks_of(
    session: AsyncSession, kind: CurationKind, ids: Collection[int]
) -> dict[int, Marks]:
    """Return the marks of those entries that have any."""
    if not ids:
        return {}
    mark, tag, links = CurationMarkRow, CurationTagRow, LINKS[kind]
    wanted = links.entry.in_(ids)
    flags = {
        row.entry_id: row
        for row in await session.execute(
            entries_with(kind, mark, wanted)
            .add_columns(
                func.bool_or(mark.favourite).label("favourite"),
                func.bool_or(mark.hidden).label("hidden"),
                func.bool_or(mark.note != "").label("noted"),
            )
            .group_by(links.entry)
        )
    }
    tags: defaultdict[int, dict[str, str]] = defaultdict(dict)
    for row in await session.execute(
        entries_with(kind, tag, wanted).add_columns(tag.tag_key, tag.tag).order_by(tag.tag_key)
    ):
        tags[row.entry_id].setdefault(row.tag_key, row.tag)
    found = {}
    for entry_id in flags.keys() | tags.keys():
        flag = flags.get(entry_id)
        found[entry_id] = Marks(
            favourite=bool(flag and flag.favourite),
            hidden=bool(flag and flag.hidden),
            tags=tuple(tags.get(entry_id, {}).values()),
            noted=bool(flag and flag.noted),
        )
    return found


class SqlCurationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def show(self, kind: CurationKind, entry_id: int) -> OwnData | None:
        records = await self._records(kind, entry_id)
        return await self._read(kind, records) if records else None

    async def change(self, kind: CurationKind, entry_id: int, change: OwnChange) -> OwnData | None:
        records = await self._records(kind, entry_id)
        if not records:
            return None
        values: dict[str, Any] = {}
        if change.favourite is not None:
            values["favourite"] = change.favourite
        if change.hidden is not None:
            values["hidden"] = change.hidden
        if change.note is not None:
            values["note"] = change.note
            values["noted_at"] = func.now() if change.note else None
        if values:
            await self._write_marks(kind, records, values)
        return await self._read(kind, records)

    async def add_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData | None:
        records = await self._records(kind, entry_id)
        if not records:
            return None
        row = CurationTagRow
        key = tag_key(tag)
        # A tag keeps the spelling it was first given.
        spelled = await self._session.scalar(
            select(row.tag).where(row.tag_key == key).order_by(row.tagged_at).limit(1)
        )
        rows = [
            {
                "kind": kind.value,
                "source": source,
                "source_key": source_key,
                "tag_key": key,
                "tag": spelled or tag,
            }
            for source, source_key in records
        ]
        await self._session.execute(insert(row).values(rows).on_conflict_do_nothing())
        return await self._read(kind, records)

    async def remove_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData | None:
        records = await self._records(kind, entry_id)
        if not records:
            return None
        row = CurationTagRow
        await self._session.execute(
            delete(row).where(
                row.kind == kind.value,
                row.tag_key == tag_key(tag),
                tuple_(row.source, row.source_key).in_(records),
            )
        )
        return await self._read(kind, records)

    async def summary(self) -> OwnSummary:
        favourites: dict[CurationKind, int] = {}
        hidden: dict[CurationKind, int] = {}
        tagged: defaultdict[str, dict[CurationKind, int]] = defaultdict(dict)
        spelled: dict[str, str] = {}
        mark, tag = CurationMarkRow, CurationTagRow
        for kind, links in LINKS.items():
            entries = func.count(links.entry.distinct())
            for found, column in ((favourites, mark.favourite), (hidden, mark.hidden)):
                statement = entries_with(kind, mark, column).with_only_columns(entries)
                found[kind] = await self._session.scalar(statement) or 0
            rows = await self._session.execute(
                entries_with(kind, tag)
                .with_only_columns(tag.tag_key, func.min(tag.tag).label("tag"), entries.label("n"))
                .group_by(tag.tag_key)
            )
            for row in rows:
                tagged[row.tag_key][kind] = row.n
                spelled[row.tag_key] = row.tag
        return OwnSummary(
            tags=tuple(TagCount(spelled[key], _counts(tagged[key])) for key in sorted(tagged)),
            favourites=_counts(favourites),
            hidden=_counts(hidden),
        )

    async def _records(self, kind: CurationKind, entry_id: int) -> list[Record]:
        links = LINKS[kind]
        rows = await self._session.execute(
            select(links.row.source, links.row.source_key)
            .where(links.entry == entry_id, *links.live)
            # One order for all writers, so that two of them cannot wait for each other.
            .order_by(links.row.source, links.row.source_key)
        )
        return [(row.source, row.source_key) for row in rows]

    async def _write_marks(
        self, kind: CurationKind, records: Sequence[Record], values: dict[str, Any]
    ) -> None:
        row = CurationMarkRow
        of_entry = and_(
            row.kind == kind.value, tuple_(row.source, row.source_key).in_(list(records))
        )
        await self._session.execute(
            insert(row)
            .values([{"kind": kind.value, "source": s, "source_key": k} for s, k in records])
            .on_conflict_do_nothing()
        )
        await self._session.execute(update(row).where(of_entry).values(values))
        await self._session.execute(
            delete(row).where(of_entry, ~row.favourite, ~row.hidden, row.note == "")
        )

    async def _read(self, kind: CurationKind, records: Sequence[Record]) -> OwnData:
        mark, tag = CurationMarkRow, CurationTagRow
        flags = (
            await self._session.execute(
                select(mark.favourite, mark.hidden, mark.note, mark.noted_at)
                .where(
                    mark.kind == kind.value,
                    tuple_(mark.source, mark.source_key).in_(list(records)),
                )
                .order_by(mark.noted_at, mark.source, mark.source_key)
            )
        ).all()
        rows = await self._session.execute(
            select(tag.tag_key, tag.tag)
            .where(tag.kind == kind.value, tuple_(tag.source, tag.source_key).in_(list(records)))
            .order_by(tag.tag_key, tag.tag)
        )
        tags: dict[str, str] = {}
        for found in rows:
            tags.setdefault(found.tag_key, found.tag)
        dates: list[datetime] = [row.noted_at for row in flags if row.noted_at]
        return OwnData(
            favourite=any(row.favourite for row in flags),
            hidden=any(row.hidden for row in flags),
            tags=tuple(tags.values()),
            note="\n\n".join(dict.fromkeys(row.note for row in flags if row.note)),
            noted_at=max(dates, default=None),
        )


def _counts(of: dict[CurationKind, int]) -> KindCounts:
    return KindCounts(
        artists=of.get(CurationKind.artist, 0),
        labels=of.get(CurationKind.label, 0),
        releases=of.get(CurationKind.group, 0),
        tracks=of.get(CurationKind.track, 0),
    )
