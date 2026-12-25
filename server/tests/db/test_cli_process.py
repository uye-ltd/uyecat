"""Installed CLI in a separate process, against real PG and a local HTTP server."""

import asyncio
import json
import os
import sys
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import urlsplit

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from uyecat_tests.factories import (
    ALBUM_ID,
    ARTIST_ID,
)
from uyecat_tests.helpers import (
    load_fixture,
)

pytestmark = [pytest.mark.db, pytest.mark.xdist_group("db")]


@pytest.fixture
def spotify_server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.reply(200, {"access_token": "test", "expires_in": 3600, "token_type": "Bearer"})

        def do_GET(self) -> None:
            routes = {
                f"/artists/{ARTIST_ID}": "artist",
                f"/artists/{ARTIST_ID}/albums": "artist_albums_page",
                f"/albums/{ALBUM_ID}": "album",
                f"/albums/{ALBUM_ID}/tracks": "album_tracks_page",
            }
            name = routes.get(urlsplit(self.path).path)
            self.reply(200 if name else 404, load_fixture(name) if name else {"error": "missing"})

        def reply(self, status: int, body: dict[str, Any]) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def test_cli_scrape_resume_and_backfill(
    tmp_path: Path,
    spotify_server: str,
    migrated_database: str,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # session_factory has reset this isolated database before any subprocess runs.
    assert session_factory is not None
    env = {k: v for k, v in os.environ.items() if not k.startswith("UYECAT_")}
    env.update(
        {
            "UYECAT_DB_URL": migrated_database,
            "UYECAT_BASE_URL": spotify_server,
            "UYECAT_TOKEN_URL": spotify_server + "/token",
            "UYECAT_CLIENT_ID": "test",
            "UYECAT_CLIENT_SECRET": "test",
            "UYECAT_ALLOW_DEPRECATED": "false",
            "UYECAT_LOG_DIR": str(tmp_path / "logs"),
        }
    )

    async def cli(*args: str) -> dict[str, Any]:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "from uyemanager.main import main; main()",
            "--output-format",
            "json",
            *args,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
        assert process.returncode == 0, stderr.decode() + stdout.decode()
        result: dict[str, Any] = json.loads(stdout)
        return result

    first = await cli("scrape", "artist", ARTIST_ID, "--no-full-tracks")
    assert first["status"] == "partial"  # unavailable compilation fixture
    assert first["counters"]["albums"] == 1
    second = await cli("task", "resume", first["task_id"])
    assert second["task_id"] == first["task_id"]
    # Only what is still missing was asked for again.
    assert second["counters"]["albums"] == 1
    assert second["attempt_counters"]["albums_skipped"] == 1
    assert second["attempt_counters"]["albums_missing"] == 1
    await cli("show", "artist", ARTIST_ID)
    await cli("task", "show", first["task_id"])
    await cli("task", "list")
    dry = await cli("backfill", "--dry-run")
    applied = await cli("backfill")
    repeated = await cli("backfill")
    assert dry["payloads_read"] == applied["payloads_read"] == repeated["payloads_read"]
