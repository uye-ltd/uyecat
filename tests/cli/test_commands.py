import json
from uuid import UUID, uuid4

import pytest
from typer.testing import CliRunner

from spotify_scraper.cli.app import app
from spotify_scraper.core.container import AppContext
from spotify_scraper.domain.models import AlbumGroup
from tests.application.fakes import FakeCatalogRepository, FakeGateway
from tests.db.factories import ALBUM_ID, ARTIST_ID, make_album, make_artist, make_link, sid

pytestmark = pytest.mark.usefixtures("context")


# --- scrape ----------------------------------------------------------------


def test_scrape_artist_reports_the_counters(runner: CliRunner) -> None:
    result = runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    assert result.exit_code == 0
    assert "succeeded" in result.output
    assert "Radiohead" in result.output


def test_scrape_artist_persists_through_the_unit_of_work(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    assert ARTIST_ID in repository.artists
    assert ALBUM_ID in repository.albums


def test_scrape_artist_as_json(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "scrape", "artist", ARTIST_ID])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["artist"]["id"] == ARTIST_ID
    assert payload["artist"]["source"] == "spotify"
    assert payload["status"] == "succeeded"
    assert payload["counters"]["albums"] == 1


def test_dry_run_writes_nothing(runner: CliRunner, repository: FakeCatalogRepository) -> None:
    result = runner.invoke(
        app, ["--output-format", "json", "scrape", "artist", ARTIST_ID, "--dry-run"]
    )

    assert json.loads(result.output)["dry_run"] is True
    assert repository.artists == {}


def test_include_groups_option_narrows_the_walk(runner: CliRunner, gateway: FakeGateway) -> None:
    gateway.links = [make_link(album_group=AlbumGroup.appears_on)]

    result = runner.invoke(
        app,
        ["--output-format", "json", "scrape", "artist", ARTIST_ID, "--include-groups", "album"],
    )

    assert json.loads(result.output)["counters"]["releases_found"] == 0


def test_no_tracks_option_skips_the_track_walk(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID, "--no-tracks"])

    assert repository.tracks == {}


def test_no_full_tracks_option_skips_the_extra_fetch(
    runner: CliRunner, gateway: FakeGateway
) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID, "--no-full-tracks"])

    assert gateway.track_batches == []


def test_an_unknown_artist_name_exits_non_zero(runner: CliRunner, gateway: FakeGateway) -> None:
    gateway.search_results = []

    result = runner.invoke(app, ["scrape", "artist", "Nobody At All"])

    assert result.exit_code == 1
    assert "no artist matches" in result.output


def test_an_invalid_release_group_is_rejected(runner: CliRunner) -> None:
    result = runner.invoke(app, ["scrape", "artist", ARTIST_ID, "--include-groups", "bootleg"])

    assert result.exit_code != 0


# --- search ----------------------------------------------------------------


def test_search_artist_prints_a_table(runner: CliRunner) -> None:
    result = runner.invoke(app, ["search", "artist", "radiohead"])

    assert result.exit_code == 0
    assert "Spotify artists" in result.output
    assert "Radiohead" in result.output


def test_search_artist_as_json(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "search", "artist", "radiohead"])

    payload = json.loads(result.output)
    assert payload[0]["id"] == ARTIST_ID
    assert payload[0]["genres"] == ["alternative rock", "art rock"]


def test_search_respects_the_limit(runner: CliRunner, gateway: FakeGateway) -> None:
    gateway.search_results = [make_artist(), make_artist(source_id=sid("second"), name="Second")]

    result = runner.invoke(
        app, ["--output-format", "json", "search", "artist", "radio", "--limit", "1"]
    )

    assert len(json.loads(result.output)) == 1


def test_search_without_matches_says_so(runner: CliRunner, gateway: FakeGateway) -> None:
    gateway.search_results = []

    result = runner.invoke(app, ["search", "artist", "nobody"])

    assert result.exit_code == 0
    assert "No matches" in result.output


# --- show ------------------------------------------------------------------


def test_show_artist_reads_from_the_database(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    repository.seed_artist(make_artist())
    repository.seed_album(make_album())
    repository.links[(ARTIST_ID, ALBUM_ID)] = make_link()

    result = runner.invoke(app, ["--output-format", "json", "show", "artist", ARTIST_ID])

    payload = json.loads(result.output)
    assert payload["artist"]["spotify_id"] == ARTIST_ID
    assert payload["artist"]["name"] == "Radiohead"
    assert payload["releases"][0]["name"] == "OK Computer"
    assert payload["releases"][0]["album_group"] == "album"


def test_show_artist_renders_a_table(runner: CliRunner, repository: FakeCatalogRepository) -> None:
    repository.seed_artist(make_artist())

    result = runner.invoke(app, ["show", "artist", ARTIST_ID])

    assert result.exit_code == 0
    assert "Radiohead" in result.output


def test_show_artist_accepts_a_stored_name(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    repository.seed_artist(make_artist())

    result = runner.invoke(app, ["--output-format", "json", "show", "artist", "radiohead"])

    assert json.loads(result.output)["artist"]["spotify_id"] == ARTIST_ID


def test_show_artist_missing_locally_exits_non_zero(runner: CliRunner) -> None:
    result = runner.invoke(app, ["show", "artist", ARTIST_ID])

    assert result.exit_code == 1
    assert "not in the local database" in result.output


def test_show_stats_lists_table_counts(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "show", "stats"])

    payload = json.loads(result.output)
    assert payload["counts"]["artists"] == 0
    assert payload["recent_tasks"] == []


def test_show_stats_includes_the_last_tasks(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["--output-format", "json", "show", "stats"])

    tasks = json.loads(result.output)["recent_tasks"]
    assert len(tasks) == 1
    assert tasks[0]["status"] == "succeeded"
    assert tasks[0]["kind"] == "artist_catalog"
    assert tasks[0]["target"] == ARTIST_ID
    assert tasks[0]["params"]["market"] == "US"


# --- tasks -----------------------------------------------------------------


def test_scrape_reports_the_task_id(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "scrape", "artist", ARTIST_ID])

    assert UUID(json.loads(result.output)["task_id"])


def test_show_task_reports_linked_entity_counts(runner: CliRunner) -> None:
    scrape = runner.invoke(app, ["--output-format", "json", "scrape", "artist", ARTIST_ID])
    task_id = json.loads(scrape.output)["task_id"]

    result = runner.invoke(app, ["--output-format", "json", "show", "task", task_id])

    payload = json.loads(result.output)
    assert payload["task"]["id"] == task_id
    assert payload["task"]["kind"] == "artist_catalog"
    assert payload["entity_counts"]["album"] == 1
    assert payload["entity_counts"]["track"] == 1
    assert payload["entity_counts"]["artist"] >= 1


def test_show_task_renders_a_table(runner: CliRunner) -> None:
    scrape = runner.invoke(app, ["--output-format", "json", "scrape", "artist", ARTIST_ID])
    task_id = json.loads(scrape.output)["task_id"]

    result = runner.invoke(app, ["show", "task", task_id])

    assert result.exit_code == 0
    assert "Linked entities" in result.output


def test_show_task_with_an_unknown_id_exits_non_zero(runner: CliRunner) -> None:
    result = runner.invoke(app, ["show", "task", str(uuid4())])

    assert result.exit_code == 1
    assert "no task with id" in result.output


def test_show_task_rejects_a_malformed_id(runner: CliRunner) -> None:
    assert runner.invoke(app, ["show", "task", "not-a-uuid"]).exit_code != 0


def test_two_scrapes_accumulate_tasks_on_the_artist(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["--output-format", "json", "show", "artist", ARTIST_ID])

    assert len(json.loads(result.output)["tasks"]) == 2


def test_show_artist_lists_the_tasks_that_found_it(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["show", "artist", ARTIST_ID])

    assert "tasks" in result.output


def test_show_stats_renders_a_table(runner: CliRunner, context: AppContext) -> None:
    assert context is not None

    result = runner.invoke(app, ["show", "stats"])

    assert result.exit_code == 0
    assert "Row counts" in result.output


def test_show_tasks_lists_recent_tasks(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["--output-format", "json", "show", "tasks"])

    payload = json.loads(result.output)
    assert len(payload) == 1
    assert payload[0]["kind"] == "artist_catalog"
    assert payload[0]["children"] == []


def test_show_tasks_renders_a_tree(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["show", "tasks"])

    assert result.exit_code == 0
    assert "Tasks" in result.output


def test_show_tasks_with_nothing_stored(runner: CliRunner) -> None:
    result = runner.invoke(app, ["show", "tasks"])

    assert result.exit_code == 0
    assert "No tasks yet" in result.output


# --- backfill --------------------------------------------------------------


def test_backfill_replays_stored_payloads(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])
    repository.albums.clear()

    result = runner.invoke(app, ["--output-format", "json", "backfill"])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["payloads_read"] > 0
    assert payload["dry_run"] is False
    assert repository.albums


def test_backfill_dry_run_writes_nothing(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])
    repository.albums.clear()

    result = runner.invoke(app, ["--output-format", "json", "backfill", "--dry-run"])

    assert json.loads(result.output)["dry_run"] is True
    assert repository.albums == {}


def test_backfill_can_target_one_endpoint(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["--output-format", "json", "backfill", "--endpoint", "/me/tracks"])

    assert json.loads(result.output)["payloads_read"] == 0


def test_backfill_renders_a_table(runner: CliRunner) -> None:
    runner.invoke(app, ["scrape", "artist", ARTIST_ID])

    result = runner.invoke(app, ["backfill"])

    assert result.exit_code == 0
    assert "payloads read" in result.output
