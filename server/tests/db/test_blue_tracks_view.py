"""Round-trip the blue_tracks catalog contract on PostgreSQL."""

import re
from typing import Any

import pytest
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from tests.db.test_migrations import (
    run_alembic,
    scratch_dsn,  # noqa: F401 - exposes the fixture to pytest
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

_PREVIOUS = "ab1200000003"
_REVISION = "ab1200000004"
_BEFORE_ISRC = "ab1200000012"
_ISRC = "ab1200000013"
_EXPLICIT = "ab1200000014"
_ARTIST_ORDER = "ab1200000015"
_COLUMNS = ["artists", "track", "album", "year"]


async def seed_catalog(dsn: str) -> None:
    engine = create_async_engine(dsn)
    statements = (
        "INSERT INTO artists (id, name) VALUES (10, 'Jane'), (11, 'Doe')",
        """
        INSERT INTO albums (id, name, release_date, label, album_type)
        VALUES (10, 'Zebra', '2020-03-01', 'Independent', 'album'),
               (11, 'Alpha', '2020-03-02', NULL, 'single'),
               (12, 'Early', '2000-01-01', NULL, 'compilation'),
               (13, 'Undated', NULL, NULL, NULL),
               (14, 'Zebra Later', '2020-03-01', NULL, 'album')
        """,
        """
        INSERT INTO tracks (id, album_id, name, duration_ms, disc_number, track_number,
                            explicit, is_local)
        SELECT demo.*, 1, 1, false, false
        FROM (VALUES (10, 10, 'Deep Blue', 120000), (11, 11, 'Deep Blue', 125000),
                     (12, 12, 'Blue', 130000), (13, 13, 'Deep Blue', 125500),
                     (14, 14, 'Deep Blue', 120500), (15, 10, 'Blues', 110000),
                     (16, NULL, 'Blue', 140000)) AS demo
        """,
        """
        INSERT INTO track_external_ids (source, external_id, track_id)
        VALUES ('spotify', 'b', 10), ('spotify', 'c', 11), ('spotify', 'early', 12),
               ('spotify', 'unknown', 13), ('spotify', 'a', 14), ('spotify', 'excluded', 15),
               ('spotify', 'uncatalogued', 16)
        """,
        """
        INSERT INTO track_artists (track_id, artist_id, position)
        VALUES (10, 11, 1), (10, 10, 0), (11, 10, 0), (11, 11, 1),
               (12, 10, 0), (13, 10, 0), (13, 11, 1), (14, 10, 0), (14, 11, 1)
        """,
        """
        INSERT INTO album_images (album_id, url, position)
        VALUES (10, 'https://i.scdn.co/secondary', 1), (10, 'https://i.scdn.co/cover', 0)
        """,
    )
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def read_catalog(
    connection: AsyncConnection,
) -> tuple[list[str], list[dict[str, Any]]]:
    result = await connection.execute(text("SELECT * FROM public.blue_tracks"))
    return list(result.keys()), [dict(row) for row in result.mappings()]


async def test_blue_tracks_keeps_legacy_values_and_lists_stable_versions(
    scratch_dsn: str,
) -> None:
    await run_alembic("upgrade", scratch_dsn, _PREVIOUS)
    await seed_catalog(scratch_dsn)
    engine = create_async_engine(scratch_dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            legacy_columns, legacy_rows = await read_catalog(connection)

        await run_alembic("upgrade", scratch_dsn, _REVISION)
        async with engine.begin() as connection:
            columns, rows = await read_catalog(connection)
            assert legacy_columns == _COLUMNS
            assert columns == [*_COLUMNS, "catalog_id", "versions"]
            assert [{column: row[column] for column in _COLUMNS} for row in rows] == legacy_rows
            assert len(rows) == 3

            entry = next(row for row in rows if row["track"] == "Deep Blue")
            assert entry["artists"] == "Jane, Doe"
            assert entry["album"] == "Alpha"
            catalog_id = entry["catalog_id"]
            assert re.fullmatch(r"[a-f0-9]{64}", catalog_id)
            assert len({row["catalog_id"] for row in rows}) == len(rows)

            versions = entry["versions"]
            assert [version["spotify_id"] for version in versions] == [
                "a",
                "b",
                "c",
                "unknown",
            ]
            assert versions[1] == {
                "spotify_id": "b",
                "album": "Zebra",
                "year": 2020,
                "duration_ms": 120000,
                "label": "Independent",
                "album_type": "album",
                "cover_url": "https://i.scdn.co/cover",
            }
            assert versions[-1]["year"] is None
            assert versions[-1]["cover_url"] is None

            await connection.execute(
                text("UPDATE albums SET release_date = '2021-01-01' WHERE id = 14")
            )
            _, updated_rows = await read_catalog(connection)
            updated_entry = next(row for row in updated_rows if row["track"] == "Deep Blue")
            assert updated_entry["catalog_id"] == catalog_id
            assert updated_entry["versions"][0]["spotify_id"] == "b"

        await run_alembic("downgrade", scratch_dsn, _PREVIOUS)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == (legacy_columns, legacy_rows)
        await run_alembic("upgrade", scratch_dsn, _REVISION)
        async with engine.connect() as connection:
            _, rows = await read_catalog(connection)
            assert (
                next(row for row in rows if row["track"] == "Deep Blue")["catalog_id"] == catalog_id
            )
    finally:
        await engine.dispose()


async def test_blue_tracks_survives_the_move_into_the_spotify_schema(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, _REVISION)
    await seed_catalog(scratch_dsn)
    engine = create_async_engine(scratch_dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            before = await read_catalog(connection)

        await run_alembic("upgrade", scratch_dsn, _BEFORE_ISRC)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
            owner = await connection.execute(
                text(
                    "SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE c.relname = 'blue_tracks'"
                )
            )
            assert owner.scalar_one() == "public"
            moved = await connection.execute(text("SELECT count(*) FROM spotify.tracks"))
            assert moved.scalar_one() == 7

        await run_alembic("downgrade", scratch_dsn, _REVISION)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
        await run_alembic("upgrade", scratch_dsn, _BEFORE_ISRC)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
    finally:
        await engine.dispose()


async def test_blue_tracks_exposes_the_isrc_of_each_version(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, _REVISION)
    await seed_catalog(scratch_dsn)
    await run_alembic("upgrade", scratch_dsn, _BEFORE_ISRC)
    engine = create_async_engine(scratch_dsn, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE spotify.tracks SET isrc = 'GBAAA2000001' WHERE id = 10")
            )
            await connection.execute(text("UPDATE spotify.tracks SET isrc = '' WHERE id = 11"))
            before = await read_catalog(connection)

        await run_alembic("upgrade", scratch_dsn, _ISRC)
        async with engine.connect() as connection:
            columns, rows = await read_catalog(connection)
        isrcs = {
            version["spotify_id"]: version.pop("isrc")
            for row in rows
            for version in row["versions"]
        }
        assert isrcs.pop("b") == "GBAAA2000001"
        assert isrcs
        assert set(isrcs.values()) == {None}
        assert (columns, rows) == before

        await run_alembic("downgrade", scratch_dsn, _BEFORE_ISRC)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
    finally:
        await engine.dispose()


async def test_blue_tracks_exposes_the_explicit_flag_of_each_version(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, _REVISION)
    await seed_catalog(scratch_dsn)
    await run_alembic("upgrade", scratch_dsn, _ISRC)
    engine = create_async_engine(scratch_dsn, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE spotify.tracks SET explicit = true WHERE id = 10")
            )
            before = await read_catalog(connection)

        await run_alembic("upgrade", scratch_dsn, _EXPLICIT)
        async with engine.connect() as connection:
            columns, rows = await read_catalog(connection)
        flags = {
            version["spotify_id"]: version.pop("explicit")
            for row in rows
            for version in row["versions"]
        }
        assert flags.pop("b") is True
        assert set(flags.values()) == {False}
        assert (columns, rows) == before

        await run_alembic("downgrade", scratch_dsn, _ISRC)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
    finally:
        await engine.dispose()


async def test_blue_tracks_orders_artists_that_share_a_position_by_id(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, _REVISION)
    await seed_catalog(scratch_dsn)
    await run_alembic("upgrade", scratch_dsn, _EXPLICIT)
    engine = create_async_engine(scratch_dsn, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            before = await read_catalog(connection)

        await run_alembic("upgrade", scratch_dsn, _ARTIST_ORDER)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
            await connection.execute(text("UPDATE spotify.track_artists SET position = 0"))
            assert await read_catalog(connection) == before
            await connection.execute(
                text("UPDATE spotify.track_artists SET position = 1 WHERE artist_id = 10")
            )
            _, rows = await read_catalog(connection)
            assert {row["artists"] for row in rows if row["track"] == "Deep Blue"} == {"Doe, Jane"}
            await connection.rollback()

        await run_alembic("downgrade", scratch_dsn, _EXPLICIT)
        async with engine.connect() as connection:
            assert await read_catalog(connection) == before
    finally:
        await engine.dispose()
