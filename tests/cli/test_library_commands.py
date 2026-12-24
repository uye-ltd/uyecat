"""The `library` and `auth` commands, against the in-memory doubles."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from tests.app.fakes import (
    FakeCatalogRepository,
    FakeLibraryGateway,
    FakeTokenStore,
    FakeUnitOfWork,
)
from tests.db.factories import (
    ALBUM_ID,
    ARTIST_ID,
    GUEST_ID,
    PLAYLIST_ID,
    make_album,
    make_artist,
    make_link,
    make_playlist_track,
    make_task,
    make_track,
    sid,
)
from uyecat.app.deepen import DeepenRequest
from uyecat.app.library_status import LibraryStatusUseCase
from uyecat.cli.app import app
from uyecat.core.settings import Settings
from uyecat.domain.models import (
    EntityLink,
    EntityType,
    Playlist,
    RateLimit,
    TaskEntityRole,
    TaskKind,
    TaskStatus,
)
from uyecat.infra.spotify.user_auth import UserToken

pytestmark = pytest.mark.usefixtures("context")
ADDED = datetime(2026, 3, 1, tzinfo=UTC)


def make_playlist(playlist_id: str = PLAYLIST_ID) -> Playlist:
    return Playlist(source_id=sid(playlist_id), name="On Repeat", snapshot_id="snap-1")


def authorize(store: FakeTokenStore, *scopes: str) -> None:
    store.tokens["client"] = UserToken(
        client_id="client",
        access_token="access",
        refresh_token="refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        scopes=tuple(scopes),
        obtained_at=datetime.now(UTC),
    )


# --- scope enforcement -----------------------------------------------------


def test_a_library_command_without_a_login_exits_non_zero(runner: CliRunner) -> None:
    result = runner.invoke(app, ["library", "followed"])

    assert result.exit_code == 1
    assert "auth login" in result.output


def test_a_missing_scope_names_the_command_that_grants_it(
    runner: CliRunner, token_store: FakeTokenStore
) -> None:
    authorize(token_store, "user-library-read")

    result = runner.invoke(app, ["library", "followed"])

    assert result.exit_code == 1
    assert "user-follow-read" in result.output


def test_playlists_need_both_playlist_scopes(
    runner: CliRunner, token_store: FakeTokenStore
) -> None:
    authorize(token_store, "playlist-read-private")

    result = runner.invoke(app, ["library", "playlists"])

    assert result.exit_code == 1
    assert "playlist-read-collaborative" in result.output


def test_owned_only_also_needs_the_profile_scope(
    runner: CliRunner, token_store: FakeTokenStore
) -> None:
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")

    result = runner.invoke(app, ["library", "playlists", "--owned-only"])

    assert result.exit_code == 1
    assert "user-read-private" in result.output


# --- the sources -----------------------------------------------------------


def test_followed_writes_the_artists(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]

    result = runner.invoke(app, ["--output-format", "json", "library", "followed"])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["source"] == "followed_artists"
    assert payload["status"] == "succeeded"
    assert payload["counters"]["artists"] == 1
    assert ARTIST_ID in repository.artists


def test_saved_tracks_writes_the_tracks(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    authorize(token_store, "user-library-read")
    library.saved_tracks = [(make_track(), ADDED)]

    result = runner.invoke(app, ["--output-format", "json", "library", "saved-tracks"])

    assert json.loads(result.output)["counters"]["tracks"] == 1
    assert repository.tracks


def test_saved_albums_writes_the_albums(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    authorize(token_store, "user-library-read")
    library.saved_albums = [(make_album(), ADDED)]

    result = runner.invoke(app, ["--output-format", "json", "library", "saved-albums"])

    assert json.loads(result.output)["counters"]["albums"] == 1
    assert ALBUM_ID in repository.albums


def test_playlists_writes_the_playlists(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: [make_playlist_track(make_track(), position=1)]}

    result = runner.invoke(app, ["--output-format", "json", "library", "playlists"])

    assert json.loads(result.output)["counters"]["playlists"] == 1
    assert PLAYLIST_ID in repository.playlists


def test_one_playlist_accepts_a_url(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    authorize(token_store, "playlist-read-private")
    library.playlists = [make_playlist()]
    library.playlist_items = {PLAYLIST_ID: []}

    result = runner.invoke(
        app,
        [
            "--output-format",
            "json",
            "library",
            "playlist",
            f"https://open.spotify.com/playlist/{PLAYLIST_ID}",
        ],
    )

    assert result.exit_code == 0
    assert library.fetched_playlists == [PLAYLIST_ID]


def test_a_malformed_playlist_reference_is_rejected(
    runner: CliRunner, token_store: FakeTokenStore
) -> None:
    authorize(token_store, "playlist-read-private")

    result = runner.invoke(app, ["library", "playlist", "not-a-playlist"])

    assert result.exit_code != 0


def test_followed_renders_a_table(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]

    result = runner.invoke(app, ["library", "followed"])

    assert result.exit_code == 0
    assert "followed_artists" in result.output


def test_an_invalid_deepen_scope_is_rejected(
    runner: CliRunner, token_store: FakeTokenStore
) -> None:
    authorize(token_store, "user-follow-read")

    result = runner.invoke(app, ["library", "deepen", "--artists", "sideways"])

    assert result.exit_code != 0


# --- auth ------------------------------------------------------------------


def test_auth_status_without_a_login(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--output-format", "json", "auth", "status"])

    assert result.exit_code == 0
    assert json.loads(result.output)["logged_in"] is False


def test_auth_status_reports_the_scopes(runner: CliRunner, token_store: FakeTokenStore) -> None:
    authorize(token_store, "user-library-read")

    result = runner.invoke(app, ["--output-format", "json", "auth", "status"])

    payload = json.loads(result.output)
    assert payload["logged_in"] is True
    assert payload["scopes"] == ["user-library-read"]


def test_auth_status_renders_a_table(runner: CliRunner, token_store: FakeTokenStore) -> None:
    authorize(token_store, "user-library-read")

    result = runner.invoke(app, ["auth", "status"])

    assert result.exit_code == 0
    assert "Authorized" in result.output


def test_auth_logout_forgets_the_login(runner: CliRunner, token_store: FakeTokenStore) -> None:
    authorize(token_store, "user-library-read")

    result = runner.invoke(app, ["auth", "logout"])

    assert result.exit_code == 0
    assert token_store.tokens == {}


def test_auth_login_needs_at_least_one_scope(runner: CliRunner) -> None:
    result = runner.invoke(app, ["auth", "login"])

    assert result.exit_code == 1
    assert "no scopes requested" in result.output


def test_a_missing_login_writes_no_task(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    """Missing consent is not a scrape failure, so it must not leave a failed task behind."""
    result = runner.invoke(app, ["library", "followed"])

    assert result.exit_code == 1
    assert repository.tasks == []


def test_deepen_without_a_login_writes_no_task(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    """It needs no scope in particular, but it does need a login."""
    result = runner.invoke(app, ["library", "deepen"])

    assert result.exit_code == 1
    assert "auth login" in result.output
    assert repository.tasks == []


def test_a_deepen_dry_run_needs_no_login(runner: CliRunner) -> None:
    result = runner.invoke(app, ["library", "deepen", "--dry-run"])

    assert result.exit_code == 0, result.output


def test_resuming_a_deepen_without_a_login_leaves_the_task_as_it_was(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    task = make_task(
        kind=TaskKind.deepen,
        status=TaskStatus.partial,
        params={"sources": ["saved_tracks"], "scope": "primary"},
    )
    asyncio.run(repository.save_task(task))

    result = runner.invoke(app, ["task", "resume", str(task.id)])

    assert result.exit_code == 1
    assert "auth login" in result.output
    assert repository.tasks == [task]


def test_auth_login_needs_no_login(
    runner: CliRunner, token_store: FakeTokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def code(*_: object, **__: object) -> str:
        return "code"

    monkeypatch.setattr("uyecat.cli.commands.auth.wait_for_code", code)

    result = runner.invoke(app, ["auth", "login", "--no-browser", "--scope", "user-library-read"])

    assert result.exit_code == 0, result.output
    assert "client" in token_store.tokens


def test_a_failed_scan_exits_non_zero(
    runner: CliRunner, token_store: FakeTokenStore, repository: FakeCatalogRepository
) -> None:
    authorize(token_store, "playlist-read-private")

    # A playlist id the gateway does not know about.
    result = runner.invoke(app, ["library", "playlist", "0" * 22])

    assert result.exit_code == 1
    # Unlike a missing login, an upstream failure is recorded as a failed task.
    assert repository.tasks[0].status is TaskStatus.failed


def test_deepen_shows_up_as_a_task_tree(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]

    runner.invoke(app, ["library", "followed"])
    runner.invoke(app, ["library", "deepen", "--from", "followed"])
    result = runner.invoke(app, ["--output-format", "json", "task", "list"])

    parent = next(task for task in json.loads(result.output)["tasks"] if task["kind"] == "deepen")
    result = runner.invoke(app, ["--output-format", "json", "task", "show", parent["id"]])

    children = json.loads(result.output)["children"]
    assert len(children) == 1
    assert children[0]["kind"] == "artist_catalog"
    assert children[0]["parent_id"] == parent["id"]


# --- incremental sweeps -----------------------------------------------------


def test_a_budget_stops_the_sweep_without_failing_it(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    """A deliberate stop is not an error: the work is committed and the run is repeatable."""
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")
    library.playlists = [make_playlist(), make_playlist("second")]

    result = runner.invoke(app, ["library", "playlists", "--max-playlists", "1"])

    assert result.exit_code == 0
    assert "budget" in result.output
    assert repository.tasks[0].status is TaskStatus.partial


def test_force_reaches_the_use_case(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")
    repository.item_snapshots[PLAYLIST_ID] = "snap-1"
    library.playlists = [make_playlist()]

    runner.invoke(app, ["library", "playlists", "--force"])

    assert library.items_requested == [PLAYLIST_ID]


@pytest.mark.parametrize("options", [[], ["--force"]])
def test_a_stopped_sweep_names_the_command_that_goes_on(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    options: list[str],
) -> None:
    """Running it again with --force would read the same playlists once more."""
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")
    library.playlists = [make_playlist(), make_playlist("second")]

    result = runner.invoke(app, ["library", "playlists", "--max-playlists", "1", *options])

    output = " ".join(result.output.replace("│", " ").split())
    assert (f"task resume {repository.tasks[0].id}" in output) is bool(options)
    assert ("re-run the same command" in output) is not bool(options)


@pytest.mark.parametrize("stale_after", ["30", "0"])
def test_a_stopped_deepen_names_the_command_that_goes_on(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
    stale_after: str,
) -> None:
    """With --stale-after 0 every run is owed everyone, the artists it has just walked too."""
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist(), make_artist(source_id=sid(GUEST_ID))]
    runner.invoke(app, ["library", "followed"])

    result = runner.invoke(
        app, ["library", "deepen", "--max-artists", "1", "--stale-after", stale_after]
    )

    output = " ".join(result.output.replace("│", " ").split())
    deepen = next(task for task in repository.tasks if task.kind is TaskKind.deepen)
    assert (f"task resume {deepen.id}" in output) is (stale_after == "0")
    assert ("re-run the same command" in output) is (stale_after != "0")


def test_an_unchanged_playlist_is_reported_as_skipped(
    runner: CliRunner,
    token_store: FakeTokenStore,
    library: FakeLibraryGateway,
    repository: FakeCatalogRepository,
) -> None:
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")
    repository.item_snapshots[PLAYLIST_ID] = "snap-1"
    library.playlists = [make_playlist()]

    result = runner.invoke(app, ["--output-format", "json", "library", "playlists"])

    assert json.loads(result.output)["attempt_counters"]["playlists_skipped"] == 1
    assert library.items_requested == []


# --- deepen and status ------------------------------------------------------


def test_a_deepen_dry_run_only_counts(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]
    runner.invoke(app, ["library", "followed"])

    result = runner.invoke(
        app, ["--output-format", "json", "library", "deepen", "--from", "followed", "--dry-run"]
    )

    report = json.loads(result.output)
    assert report["dry_run"] is True
    assert report["candidates"] == 1
    assert report["child_task_ids"] == []


def test_deepen_narrows_to_the_named_source(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]
    runner.invoke(app, ["library", "followed"])

    result = runner.invoke(
        app,
        ["--output-format", "json", "library", "deepen", "--from", "saved-albums", "--dry-run"],
    )

    assert json.loads(result.output)["candidates"] == 0


def test_status_reports_what_is_stored(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    authorize(token_store, "playlist-read-private", "playlist-read-collaborative")
    library.playlists = [make_playlist()]
    runner.invoke(app, ["library", "playlists"])

    result = runner.invoke(app, ["--output-format", "json", "library", "status"])

    view = json.loads(result.output)
    assert view["playlists"] == 1
    assert view["playlists_fresh"] == 1


def test_status_renders_a_table(runner: CliRunner) -> None:
    result = runner.invoke(app, ["library", "status"])

    assert result.exit_code == 0
    assert "artists owed" in result.output


# --- quota ------------------------------------------------------------------


def blocked(repository: FakeCatalogRepository, group: str, minutes: int) -> None:
    now = datetime.now(UTC)
    repository.limits[group] = RateLimit(
        endpoint_group=group,
        endpoint=f"/{group}/playlists",
        resets_at=now + timedelta(minutes=minutes),
        observed_at=now,
    )


def test_status_says_when_a_blocked_group_lifts(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    """The question this answers is "when can I run again", so it prints the moment."""
    blocked(repository, "me", minutes=46)

    result = runner.invoke(app, ["library", "status"])

    assert "blocked until" in result.output
    assert "UTC" in result.output


def test_status_shows_an_elapsed_refusal_as_clear(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    blocked(repository, "search", minutes=-120)

    result = runner.invoke(app, ["library", "status"])

    assert "clear" in result.output
    assert "blocked until" not in result.output


def test_status_reports_quota_as_json(runner: CliRunner, repository: FakeCatalogRepository) -> None:
    blocked(repository, "me", minutes=46)
    blocked(repository, "search", minutes=-120)

    result = runner.invoke(app, ["--output-format", "json", "library", "status"])

    quota = json.loads(result.output)["quota"]
    assert quota["me"]["blocked"] is True
    assert quota["search"]["blocked"] is False


def test_status_without_any_refusal_says_so(runner: CliRunner) -> None:
    result = runner.invoke(app, ["library", "status"])

    assert result.exit_code == 0
    assert "nothing refused yet" in result.output


# --- deepen cost ------------------------------------------------------------


def test_deepen_narrows_the_release_groups(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    """`appears_on` is three quarters of an average artist and is other people's records."""
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]
    runner.invoke(app, ["library", "followed"])

    result = runner.invoke(
        app,
        ["library", "deepen", "--from", "followed", "--include-groups", "album,single"],
    )

    assert result.exit_code == 0


def test_an_unknown_release_group_is_rejected(runner: CliRunner) -> None:
    result = runner.invoke(app, ["library", "deepen", "--include-groups", "sideways"])

    assert result.exit_code != 0


def test_status_admits_it_cannot_estimate_yet(runner: CliRunner) -> None:
    """Nothing walked means no average; a dash beats a number we invented."""
    result = runner.invoke(app, ["library", "status"])

    assert "nothing walked yet" in result.output


def test_status_estimates_from_walks_already_done(
    runner: CliRunner, repository: FakeCatalogRepository
) -> None:
    repository.links[(ARTIST_ID, ALBUM_ID)] = make_link()

    result = runner.invoke(app, ["--output-format", "json", "library", "status"])

    assert json.loads(result.output)["deepen_remaining"] >= 0
    assert "deepen cost" not in result.output


def test_status_owes_what_deepen_would_walk(
    runner: CliRunner, token_store: FakeTokenStore, library: FakeLibraryGateway
) -> None:
    """With the default settings, which name a market and four release groups."""
    authorize(token_store, "user-follow-read")
    library.followed = [make_artist()]
    runner.invoke(app, ["library", "followed"])

    def status(*options: str) -> dict[str, object]:
        result = runner.invoke(app, ["--output-format", "json", "library", "status", *options])
        payload: dict[str, object] = json.loads(result.output)
        return payload

    assert status()["deepen_remaining"] == 1

    result = runner.invoke(app, ["library", "deepen"])

    assert result.exit_code == 0, result.output
    assert status()["deepen_remaining"] == 0
    # Walked without full tracks, so with them it is still owed, at a higher price.
    assert status("--full-tracks")["deepen_remaining"] == 1
    assert status("--include-groups", "album")["deepen_remaining"] == 1


@pytest.mark.parametrize(
    ("configured", "options", "expected"),
    [(False, ["--full-tracks"], True), (True, [], False)],
)
def test_the_full_tracks_option_decides_whatever_is_configured(
    runner: CliRunner,
    token_store: FakeTokenStore,
    repository: FakeCatalogRepository,
    settings: Settings,
    configured: bool,
    options: list[str],
    expected: bool,
) -> None:
    authorize(token_store)
    settings.scrape.fetch_full_tracks = configured

    runner.invoke(app, ["library", "deepen", *options])

    assert repository.tasks[-1].params["fetch_full_tracks"] is expected


def test_status_prices_the_run_deepen_would_make(repository: FakeCatalogRepository) -> None:
    async def seed() -> None:
        for index in range(100):
            await repository.upsert_artist_album_links(
                [make_link(album_source_id=sid(f"album-{index}"))]
            )

    asyncio.run(seed())
    view = LibraryStatusUseCase(lambda task_id=None: FakeUnitOfWork(repository, task_id=task_id))

    cheap = asyncio.run(view.execute(DeepenRequest()))
    dear = asyncio.run(view.execute(DeepenRequest(fetch_full_tracks=True)))

    assert (cheap.cost.requests_per_artist, dear.cost.requests_per_artist) == (
        1 + 3 + 5,
        1 + 3 + 5 + 25,
    )


def test_status_prices_with_the_configured_page_size_and_mode(
    runner: CliRunner, repository: FakeCatalogRepository, settings: Settings
) -> None:
    """One artist owed, another walked: 30 albums, read in strict mode ten to a page."""
    settings.api.allow_deprecated = False
    settings.scrape.album_page_size = 10

    async def seed() -> None:
        task = make_task(kind=TaskKind.followed_artists)
        await repository.save_task(task)
        await repository.upsert_artists([make_artist(source_id=sid(GUEST_ID))])
        await repository.link_entities(
            task.id,
            EntityType.artist,
            [EntityLink(source_id=sid(GUEST_ID), role=TaskEntityRole.member)],
        )
        await repository.upsert_artist_album_links(
            [make_link(album_source_id=sid(f"album-{index}")) for index in range(30)]
        )

    asyncio.run(seed())
    options = ["--include-groups", "album"]

    result = runner.invoke(app, ["--output-format", "json", "library", "status", *options])

    assert json.loads(result.output)["deepen_estimated_requests"] == 1 + 3 + 30
