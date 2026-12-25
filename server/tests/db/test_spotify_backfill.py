"""A page of payloads is written at once, and stores what replaying them one by one would."""

import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Table, event, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.db.conftest import (
    TABLES,
)
from uyecat.domain.models import (
    EntityType,
    RawPayload,
)
from uyecat.domain.ports import (
    UnitOfWorkFactory,
)
from uyecat.infra.spotify.decoder import (
    SpotifyPayloadDecoder,
)
from uyecat_tests.factories import (
    make_album,
    make_artist,
    make_raw_payload,
    make_track,
    sid,
)
from uyemanager.app.backfill import (
    BackfillUseCase,
)
from uyemanager.infra.db.identity import (
    REGISTRY,
)
from uyemanager.infra.db.models import (
    Base,
    GenreRow,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

ARTISTS = ("artist-0", "artist-1", "artist-2")
ALBUMS = ("album-0", "album-1")
# Albums share tracks: one id may be listed by several of them.
TRACKS = {
    "track-0": ("album-0",),
    "track-1": ("album-0", "album-1"),
    "track-2": ("album-1", "album-0", "album-2"),
}
PLAYLISTS = ("playlist-0", "playlist-1")


class Payloads:
    """Random answers about a few entities; no two versions of one entity agree."""

    def __init__(self, seed: int) -> None:
        self._random = random.Random(seed)  # noqa: S311 - reproducible, not secret
        self._version = 0

    def _some(self, **fields: Any) -> dict[str, Any]:  # noqa: ANN401
        """Leave some fields out, as the API does with deprecated and optional ones."""
        return {key: value for key, value in fields.items() if self._random.random() < 0.6}

    def _identity(self, kind: str, value: str) -> dict[str, Any]:
        self._version += 1
        return {
            "id": value,
            "name": f"{value} v{self._version}",
            "uri": f"spotify:{kind}:{value}",
            "href": f"https://api/{value}",
            "external_urls": {"spotify": f"https://open/{value}"},
        }

    def _pick(self, *values: str) -> list[str]:
        return self._random.sample(values, self._random.randint(0, len(values)))

    def _images(self) -> list[dict[str, Any]]:
        return [{"url": url, "width": self._version} for url in self._pick("i1", "i2", "i3")]

    def _credits(self) -> list[dict[str, Any]]:
        return [self._identity("artist", value) for value in self._pick(*ARTISTS)]

    def _restriction(self) -> dict[str, str]:
        return {"reason": self._random.choice(["market", "product"])}

    def artist(self, value: str) -> dict[str, Any]:
        return self._identity("artist", value) | self._some(
            popularity=self._version,
            followers={"total": self._version},
            genres=self._pick("rock", "jazz", "folk"),
            images=self._images(),
        )

    def simplified_album(self, value: str) -> dict[str, Any]:
        return self._identity("album", value) | self._some(
            album_type=self._random.choice(["album", "single"]),
            total_tracks=self._version,
            release_date=self._random.choice(["1997", "1997-05", "1997-05-28"]),
            images=self._images(),
            artists=self._credits(),
            available_markets=self._pick("US", "DE"),
            restrictions=self._restriction(),
        )

    def album(self, value: str) -> dict[str, Any]:
        tracks = [self.simplified_track(t) for t, albums in TRACKS.items() if value in albums]
        return self.simplified_album(value) | self._some(
            label=f"label {self._version}",
            popularity=self._version,
            copyrights=[{"text": f"c {self._version}", "type": "C"}] * self._random.randint(0, 2),
            external_ids=self._some(upc=f"upc {self._version}", ean=f"ean {self._version}"),
            tracks={"items": tracks, "total": len(tracks)},
        )

    def simplified_track(self, value: str) -> dict[str, Any]:
        return self._identity("track", value) | self._some(
            disc_number=self._version,
            track_number=self._version,
            duration_ms=self._version,
            explicit=self._random.random() < 0.5,
            is_playable=self._random.choice([True, False, None]),
            preview_url=f"preview {self._version}",
            restrictions=self._random.choice([self._restriction(), None]),
            linked_from={"id": f"linked {self._version}"},
            artists=self._credits(),
            available_markets=self._pick("US", "DE", "FR"),
        )

    def track(self, value: str) -> dict[str, Any]:
        return (
            self.simplified_track(value)
            | {"album": self.simplified_album(self._random.choice(TRACKS[value]))}
            | self._some(
                popularity=self._version,
                external_ids=self._random.choice(
                    [self._some(isrc=f"isrc {self._version}", ean="ean"), None]
                ),
            )
        )

    def playlist(self, value: str) -> dict[str, Any]:
        return self._identity("playlist", value) | self._some(
            description=f"about {self._version}",
            snapshot_id=f"snapshot {self._version}",
            owner={"id": "igor"},
            images=self._images(),
            items={"total": self._version},
        )

    def stored(self) -> list[RawPayload]:
        """One payload per entity and endpoint, as the table allows, in a random order."""
        entries: list[tuple[EntityType, str, str, dict[str, Any]]] = []
        for value in ARTISTS:
            entries.append((EntityType.artist, value, "/me/following", self.artist(value)))
            entries.append((EntityType.artist, value, f"/artists/{value}", self.artist(value)))
        for value in ALBUMS:
            entries.append((EntityType.album, value, "/me/albums", {"album": self.album(value)}))
            entries.append((EntityType.album, value, f"/albums/{value}", self.album(value)))
        for value, albums in TRACKS.items():
            for endpoint, payload in (
                ("/me/tracks", {"track": self.track(value)}),
                ("/playlists/playlist-0/items", {"item": self.track(value)}),
                ("/playlists/playlist-1/items", {"track": self.track(value)}),
                (f"/tracks/{value}", self.track(value)),
                *((f"/albums/{a}/tracks", self.simplified_track(value)) for a in albums),
            ):
                entries.append((EntityType.track, value, endpoint, payload))
        for value in PLAYLISTS:
            listed, alone = self.playlist(value), self.playlist(value)
            entries.append((EntityType.playlist, value, "/me/playlists", listed))
            entries.append((EntityType.playlist, value, f"/playlists/{value}", alone))
        self._random.shuffle(entries)
        kept = entries[: self._random.randint(len(entries) // 2, len(entries))]
        return [
            make_raw_payload(
                entity_type=entity_type,
                entity_source_id=sid(value),
                endpoint=endpoint,
                payload=payload,
                # Several share a moment, which the row id then settles.
                fetched_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index // 3),
            )
            for index, (entity_type, value, endpoint, payload) in enumerate(kept)
        ]


async def contents(session: AsyncSession) -> dict[str, list[str]]:
    """Every catalog row with internal ids replaced, since the order of minting may differ."""
    names: dict[Table, dict[int, str]] = {
        GenreRow.__table__: {  # type: ignore[dict-item]
            row.id: row.name for row in await session.execute(select(GenreRow.id, GenreRow.name))
        }
    }
    for tables in REGISTRY.values():
        external: Table = tables.external.__table__
        rows = await session.execute(select(external.c[tables.fk], external.c.external_id))
        names[tables.entity.__table__] = {row[0]: row[1] for row in rows}

    # A genre only an outdated payload names is not re-created, and nothing refers to it.
    skipped = {"raw_payloads", "genres"}
    found = {}
    for table in Base.metadata.sorted_tables:
        if table.schema != "spotify" or table.name in skipped:
            continue
        shown = []
        for row in (await session.execute(select(table))).mappings():
            values = {}
            for column in table.columns:
                if column.name in ("created_at", "updated_at"):
                    continue
                owner = next((key.column.table for key in column.foreign_keys), table)
                known = names.get(owner) if column.foreign_keys or column.name == "id" else None
                value = row[column.name]
                values[column.name] = known[value] if known is not None else value
            shown.append(repr(values))
        found[table.name] = sorted(shown)
    return found


async def replay(
    uow_factory: UnitOfWorkFactory,
    session_factory: async_sessionmaker[AsyncSession],
    raws: Sequence[RawPayload],
    batch_size: int,
) -> tuple[dict[str, list[str]], dict[str, int]]:
    async with session_factory() as session:
        await session.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        await session.commit()
    async with uow_factory() as uow:
        # Some of it is stored already, with values no payload has.
        before = datetime(2025, 1, 1, tzinfo=UTC)
        await uow.catalog.upsert_artists(
            [make_artist(source_id=sid("artist-0"), fetched_at=before)]
        )
        album = sid("album-0")
        await uow.catalog.upsert_albums([make_album(source_id=album, fetched_at=before)])
        await uow.catalog.upsert_tracks(
            [make_track(source_id=sid("track-0"), album_source_id=album, fetched_at=before)]
        )
        await uow.payloads.upsert_raw_payloads(raws)
        await uow.commit()
    report = await BackfillUseCase(
        uow_factory, SpotifyPayloadDecoder(), batch_size=batch_size
    ).execute()
    assert report.payloads_read == len(raws)
    async with session_factory() as session:
        return await contents(session), report.counters


@pytest.mark.parametrize("seed", range(12))
async def test_a_page_stores_what_its_payloads_store_one_by_one(
    uow_factory: UnitOfWorkFactory,
    session_factory: async_sessionmaker[AsyncSession],
    seed: int,
) -> None:
    raws = Payloads(seed).stored()

    one_by_one, counted = await replay(uow_factory, session_factory, raws, 1)
    at_once, counted_at_once = await replay(uow_factory, session_factory, raws, 1000)
    in_pages, _ = await replay(uow_factory, session_factory, raws, 7)

    assert one_by_one["tracks"]
    assert len(one_by_one["album_tracks"]) > len(one_by_one["tracks"])
    assert at_once == one_by_one
    assert in_pages == one_by_one
    assert counted_at_once == counted  # what the payloads held, repeats included


async def test_the_statements_of_a_page_do_not_grow_with_it(
    uow_factory: UnitOfWorkFactory,
    session_factory: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
) -> None:
    assert session_factory is not None  # has emptied the tables
    raws = []
    for number in range(150):
        track = Payloads(1).track("track-0")
        track |= {"id": f"t{number}"}
        track["album"] = track["album"] | {"id": f"a{number}"}
        raws.append(
            make_raw_payload(
                entity_type=EntityType.track,
                entity_source_id=sid(f"t{number}"),
                endpoint="/me/tracks",
                payload={"track": track},
            )
        )
    async with uow_factory() as uow:
        await uow.payloads.upsert_raw_payloads(raws)
        await uow.commit()
    statements: list[str] = []
    event.listen(
        engine.sync_engine,
        "before_cursor_execute",
        lambda *args: statements.append(args[2]),
    )

    await BackfillUseCase(uow_factory, SpotifyPayloadDecoder(), batch_size=150).execute()

    assert len(statements) < 50  # a dozen for every payload before
