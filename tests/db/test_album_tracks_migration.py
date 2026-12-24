"""`spotify.album_tracks` starts from the album that every track knows."""

import pytest

from tests.db.test_migrations import run_alembic, scratch_dsn, table_names
from tests.db.test_task_journal_migration import sql

__all__ = ["scratch_dsn"]

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]

BEFORE = "ab1200000017"
LINKS = """
    SELECT a.external_id, t.external_id, l.disc_number, l.track_number
    FROM spotify.album_tracks l
    JOIN spotify.album_external_ids a USING (album_id)
    JOIN spotify.track_external_ids t USING (track_id)
    ORDER BY 1, 2
"""
OWNERS = "SELECT id, album_id FROM spotify.tracks ORDER BY id"


async def fill(dsn: str) -> None:
    """Albums 'a' and 'b' both list track 't'; 'b' was written last and took it."""
    await sql(
        dsn,
        "INSERT INTO spotify.albums (id, name, album_type, total_tracks)"
        " VALUES (1, 'A', 'album', 2), (2, 'B', 'album', 1)",
        "INSERT INTO spotify.album_external_ids (source, external_id, album_id)"
        " VALUES ('spotify', 'a', 1), ('spotify', 'b', 2)",
        "INSERT INTO spotify.tracks (id, album_id, name, disc_number, track_number, duration_ms,"
        " explicit, is_local) VALUES (1, 1, 'Own', 1, 1, 0, false, false),"
        " (2, 2, 'Shared', 2, 5, 0, false, false), (3, NULL, '', 1, 1, 0, false, false)",
        "INSERT INTO spotify.track_external_ids (source, external_id, track_id)"
        " VALUES ('spotify', 'own', 1), ('spotify', 't', 2), ('spotify', 'unwritten', 3)",
    )


async def test_the_upgrade_takes_the_links_the_tracks_have(scratch_dsn: str) -> None:
    await run_alembic("upgrade", scratch_dsn, BEFORE)
    await fill(scratch_dsn)
    owners = await sql(scratch_dsn, OWNERS)

    await run_alembic("upgrade", scratch_dsn, "head")

    assert await sql(scratch_dsn, LINKS) == [("a", "own", 1, 1), ("b", "t", 2, 5)]
    assert await sql(scratch_dsn, OWNERS) == owners

    await run_alembic("downgrade", scratch_dsn, BEFORE)

    assert "spotify.album_tracks" not in await table_names(scratch_dsn)
    assert await sql(scratch_dsn, OWNERS) == owners
