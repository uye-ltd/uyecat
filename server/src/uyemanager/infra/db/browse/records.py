"""The stored responses of one source record, as they came.

Only the raw payload tables of the sources are read, never the tokens. Of a stored Bandcamp
page only the data describing what it shows is given: the page as a whole holds the session
of whoever fetched it, and addresses that play the tracks.
"""

import asyncio
import json
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.models import (
    DataSource,
    EntityType,
)
from uyecat.infra.bandcamp.parser import (
    embedded_data,
)
from uyemanager.domain.browse import (
    RawRecord,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    SourceKey,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampRawPayloadRow,
)
from uyemanager.infra.db.browse.common import (
    as_text,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsRawPayloadRow,
)
from uyemanager.infra.db.models import (
    AlbumExternalIdRow,
    ArtistExternalIdRow,
    RawPayloadRow,
)

# What one record may weigh in an answer, and a stored page before it is read at all.
MAX_BYTES: Final = 1024 * 1024
_MAX_PAGE_BYTES: Final = 4 * 1024 * 1024


async def raw(session: AsyncSession, kind: CatalogKind, key: SourceKey) -> Sequence[RawRecord]:
    if key.source is CatalogSource.spotify:
        return await _spotify(session, kind, key.key)
    if key.source is CatalogSource.discogs:
        return await _discogs(session, kind, key.key)
    return await _bandcamp(session, kind, key.key)


async def _spotify(session: AsyncSession, kind: CatalogKind, key: str) -> list[RawRecord]:
    if kind is CatalogKind.label:
        return []
    artist = kind is CatalogKind.artist
    ids: Any = ArtistExternalIdRow if artist else AlbumExternalIdRow
    internal = (
        select(ids.artist_id if artist else ids.album_id)
        .where(ids.source == DataSource.spotify, ids.external_id == key)
        .scalar_subquery()
    )
    row = RawPayloadRow
    of = (
        row.source == DataSource.spotify,
        row.entity_type == (EntityType.artist if artist else EntityType.album),
        row.entity_id == internal,
    )
    return await _json(session, row, of)


async def _discogs(session: AsyncSession, kind: CatalogKind, key: str) -> list[RawRecord]:
    form, _, number = key.rpartition(":")
    entity = form or ("release" if kind is CatalogKind.group else kind.value)
    row = DiscogsRawPayloadRow
    return await _json(session, row, (row.entity_type == entity, row.entity_id == int(number)))


async def _json(session: AsyncSession, row: Any, of: tuple[Any, ...]) -> list[RawRecord]:  # noqa: ANN401
    """Read JSON payloads, leaving those that are too large in the database."""
    size = func.octet_length(as_text(row.payload))
    found = await session.execute(
        select(
            row.endpoint,
            row.fetched_at,
            size,
            # NULL keeps what will not be given out from being sent at all.
            func.nullif(size <= MAX_BYTES, False),
        )
        .where(*of)
        .order_by(row.endpoint)
    )
    records = []
    for endpoint, fetched_at, length, fits in found.all():
        data = None
        if fits:
            data = await session.scalar(select(row.payload).where(*of, row.endpoint == endpoint))
        records.append(RawRecord(endpoint, fetched_at, length, data, truncated=not fits))
    return records


async def _bandcamp(session: AsyncSession, kind: CatalogKind, key: str) -> list[RawRecord]:
    head, _, tail = key.partition(":")
    if kind is CatalogKind.artist:
        entity, number = "account", head
    elif kind is CatalogKind.label:
        if head != "account":
            return []
        entity, number = "account", tail
    else:
        entity, number = head, tail
    row = BandcampRawPayloadRow
    of = (row.entity_type == entity, row.entity_id == int(number))
    size = func.octet_length(row.body)
    found = (await session.execute(select(row.fetched_at, size).where(*of))).one_or_none()
    if found is None:
        return []
    fetched_at, length = found
    data = None
    if length <= _MAX_PAGE_BYTES:
        body = await session.scalar(select(row.body).where(*of)) or ""
        data = await asyncio.to_thread(embedded_data, body)
        length = len(json.dumps(data, ensure_ascii=False).encode())
    fits = data is not None and length <= MAX_BYTES
    return [RawRecord(entity, fetched_at, length, data if fits else None, truncated=not fits)]
