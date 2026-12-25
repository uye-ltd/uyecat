"""Goals, their options, and the tasks they turn into."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from tests.jobs.fakes import (
    BANDCAMP,
    DEFAULTS,
    DISCOGS,
    NOW,
    SPOTIFY,
    artist_job,
)
from uyecat.app.dto import (
    ScrapeRequest,
)
from uyecat.app.scan_library import (
    LibrarySource,
    ScanRequest,
)
from uyecat.app.scrape_bandcamp import (
    BandcampAccountRequest,
    BandcampArtistRequest,
    BandcampLabelRequest,
    BandcampReleaseRequest,
)
from uyecat.app.scrape_discogs import (
    DiscogsRequest,
)
from uyecat.app.scrape_label import (
    LabelRequest,
)
from uyecat.app.task_requests import (
    bandcamp_request,
    discogs_request,
)
from uyecat.app.tasks import (
    fresh_since,
)
from uyecat.domain.discogs import (
    DiscogsTarget,
)
from uyecat.domain.models import (
    AlbumGroup,
    DeepScope,
    PlaylistFilter,
    ScrapeTask,
    TaskKind,
    TaskSource,
    TaskStatus,
)
from uyemanager.app.deepen import (
    DeepenRequest,
)
from uyemanager.app.resume import (
    ResumeSpec,
    decode_spotify,
)
from uyemanager.jobs.goals import (
    GOALS,
    OptionType,
    SubjectKind,
    complete,
)
from uyemanager.jobs.models import (
    Depth,
    Goal,
    InvalidJobError,
    JobRequest,
    JobStep,
    OptionValue,
    Subject,
)
from uyemanager.jobs.planner import (
    plan,
)
from uyemanager.jobs.settings import (
    ScanSettings,
)

EVER = datetime.fromtimestamp(0, UTC)
ME = Subject("me", "me")
LIST = Subject("p" * 22, "Mix")


def request(
    goal: Goal,
    source: TaskSource = SPOTIFY,
    subject: Subject | None = None,
    *,
    depth: Depth | None = None,
    **options: OptionValue,
) -> JobRequest:
    subjects = {source: subject} if subject else {}
    return JobRequest(goal, (source,), "", subjects, depth, {source: options})


def steps(
    asked: JobRequest, *, repeated: bool = False, defaults: ScrapeRequest = DEFAULTS
) -> tuple[JobStep, ...]:
    settings = ScanSettings(stale_after_days=14)
    return plan(uuid4(), complete(asked), settings=settings, defaults=defaults, repeated=repeated)


def task(step: JobStep) -> ScrapeTask:
    return ScrapeTask(
        id=uuid4(),
        source=step.source,
        kind=step.kind,
        status=TaskStatus.running,
        started_at=NOW,
        target=step.target,
        params=dict(step.params),
    )


def decoded(step: JobStep) -> object:
    """Read a step back as the worker will, by its task, with other defaults than its own."""
    if step.source is DISCOGS:
        return discogs_request(task(step))
    if step.source is BANDCAMP:
        return bandcamp_request(task(step))
    spec: ResumeSpec = decode_spotify(task(step), ScrapeRequest("other", market="XX"))
    return spec.request


OWN = (AlbumGroup.album, AlbumGroup.single, AlbumGroup.compilation)
ARTIST = Subject("4" * 22, "Burial")
PAGE = Subject("https://burial.bandcamp.com", "Burial")


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        (
            request(Goal.artist_releases, SPOTIFY, ARTIST),
            [ScrapeRequest(ARTIST.key, "DE", OWN)],
        ),
        (
            request(Goal.artist_appearances, SPOTIFY, ARTIST, full_tracks=False),
            [ScrapeRequest(ARTIST.key, "DE", tuple(AlbumGroup), fetch_full_tracks=False)],
        ),
        (
            request(Goal.artist_releases, DISCOGS, Subject("42", "Burial")),
            [DiscogsRequest(DiscogsTarget.artist, 42, refresh=True)],
        ),
        (
            request(Goal.artist_appearances, DISCOGS, Subject("42", "Burial"), refetch=True),
            [DiscogsRequest(DiscogsTarget.artist, 42, force=True, all_roles=True)],
        ),
        (
            request(Goal.label_releases, DISCOGS, Subject("9", "Hyperdub")),
            [DiscogsRequest(DiscogsTarget.label, 9, refresh=True)],
        ),
        (
            request(Goal.artist_releases, BANDCAMP, PAGE, strict=True),
            [BandcampArtistRequest("Burial", refresh=True, account_url=PAGE.key, strict=True)],
        ),
        (
            request(Goal.artist_appearances, BANDCAMP, PAGE),
            [
                BandcampArtistRequest(
                    "Burial", refresh=True, account_url=PAGE.key, with_features=True
                )
            ],
        ),
        (
            request(Goal.label_releases, BANDCAMP, PAGE),
            [BandcampLabelRequest("Burial", refresh=True, account_url=PAGE.key)],
        ),
        (
            request(Goal.bandcamp_account, BANDCAMP, PAGE, refetch=True),
            [BandcampAccountRequest(PAGE.key, force=True)],
        ),
        (
            request(Goal.bandcamp_release, BANDCAMP, PAGE),
            [BandcampReleaseRequest(PAGE.key)],
        ),
        (
            request(Goal.label_releases, SPOTIFY, Subject("Hyper Dub", "Hyper Dub")),
            [LabelRequest("Hyper Dub", market="DE")],
        ),
        (
            request(
                Goal.label_releases,
                SPOTIFY,
                Subject("Hyperdub", "Hyperdub"),
                exact=True,
                year_from=2004,
                year_to=2007,
            ),
            [LabelRequest("Hyperdub", exact=True, years=(2004, 2007), market="DE")],
        ),
        (
            request(Goal.saved_albums, depth=Depth.listed),
            [ScanRequest(LibrarySource.saved_albums, market="DE")],
        ),
        (
            request(Goal.followed_artists, depth=Depth.releases),
            [
                ScanRequest(LibrarySource.followed_artists, market="DE"),
                DeepenRequest(
                    (TaskKind.followed_artists,),
                    market="DE",
                    stale_after=timedelta(days=14),
                    albums_fresh_since=EVER,
                ),
            ],
        ),
        (
            request(Goal.saved_tracks, depth=Depth.releases, scope="all", refetch=True),
            [
                ScanRequest(LibrarySource.saved_tracks, force=True, market="DE"),
                DeepenRequest(
                    (TaskKind.saved_tracks,),
                    DeepScope.all,
                    market="DE",
                    stale_after=timedelta(0),
                ),
            ],
        ),
        (
            request(Goal.own_playlists, subject=ME, depth=Depth.releases),
            [
                ScanRequest(LibrarySource.my_playlists, owned_only=True, market="DE"),
                DeepenRequest(
                    (TaskKind.my_playlists, TaskKind.playlist),
                    market="DE",
                    stale_after=timedelta(days=14),
                    albums_fresh_since=EVER,
                    playlists=PlaylistFilter(owner_id="me"),
                ),
            ],
        ),
        (
            request(
                Goal.playlist,
                subject=LIST,
                depth=Depth.releases,
                include_groups=("appears_on", "album"),
                full_tracks=True,
            ),
            [
                ScanRequest(LibrarySource.playlist, LIST.key, market="DE"),
                DeepenRequest(
                    (TaskKind.my_playlists, TaskKind.playlist),
                    market="DE",
                    include_groups=(AlbumGroup.album, AlbumGroup.appears_on),
                    fetch_full_tracks=True,
                    stale_after=timedelta(days=14),
                    albums_fresh_since=EVER,
                    playlists=PlaylistFilter(playlist_id=LIST.key),
                ),
            ],
        ),
    ],
)
def test_every_goal_becomes_tasks_that_can_be_read_back(
    asked: JobRequest, expected: list[object]
) -> None:
    planned = steps(asked)

    assert [decoded(step) for step in planned] == expected
    assert [step.sequence for step in planned] == list(range(len(planned)))
    assert [step.large for step in planned] == [step.kind is TaskKind.deepen for step in planned]


def test_all_goals_are_covered_above() -> None:
    marks = test_every_goal_becomes_tasks_that_can_be_read_back.pytestmark  # type: ignore[attr-defined]
    planned = {case[0].goal: case[0] for mark in marks for case in mark.args[1]}
    assert set(planned) == set(Goal) == set(GOALS)


def test_a_repeat_looks_only_for_what_is_new_but_at_everyone() -> None:
    asked = request(Goal.followed_artists, depth=Depth.releases, refetch=True)
    scan, deepen = steps(asked, repeated=True)
    walk = decoded(deepen)

    assert scan.params["force"] is False
    assert isinstance(walk, DeepenRequest)
    assert (walk.stale_after, walk.albums_fresh_since) == (timedelta(0), EVER)

    (discogs,) = steps(request(Goal.artist_releases, DISCOGS, ARTIST, refetch=True), repeated=True)
    assert (discogs.params["force"], discogs.params["refresh"]) == (False, True)


def test_a_spotify_walk_passes_over_what_is_stored_unless_told_otherwise() -> None:
    (new,) = steps(request(Goal.artist_releases, SPOTIFY, ARTIST))
    (again,) = steps(request(Goal.artist_releases, SPOTIFY, ARTIST, refetch=True))

    assert fresh_since(task(new)) == EVER
    assert fresh_since(task(again)) == NOW


def test_each_source_gets_its_own_steps() -> None:
    planned = steps(artist_job(BANDCAMP, SPOTIFY, DISCOGS))

    assert [step.source for step in planned] == [SPOTIFY, DISCOGS, BANDCAMP]
    assert {step.unit for step in planned} == {"releases"}


def test_the_configuration_goes_into_the_steps() -> None:
    defaults = replace(DEFAULTS, market=None, store_raw_payloads=False, fetch_tracks=False)
    asked = [
        request(Goal.artist_releases, SPOTIFY, ARTIST),
        request(Goal.saved_albums, depth=Depth.releases),
        artist_job(DISCOGS),
        artist_job(BANDCAMP),
    ]
    for step in (step for one in asked for step in steps(one, defaults=defaults)):
        assert step.params["store_raw_payloads"] is False
        assert step.params.get("market") is None
        assert step.params.get("fetch_tracks", step.params.get("fetch_album_tracks")) is not True


# -- What a goal refuses -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "problem"),
    [
        (JobRequest(Goal.saved_albums, ()), "at least one source"),
        (request(Goal.saved_albums, DISCOGS, depth=Depth.listed), "discogs cannot"),
        (request(Goal.saved_albums), "choose a depth"),
        (request(Goal.artist_releases), "nothing chosen in spotify"),
        (request(Goal.artist_releases, subject=Subject(" ", "x")), "no key"),
        (
            JobRequest(Goal.artist_releases, (DISCOGS,), subjects={DISCOGS: Subject("x", "x")}),
            "known by its number",
        ),
        (
            JobRequest(Goal.artist_releases, (BANDCAMP,), subjects={BANDCAMP: Subject("x", "x")}),
            "known by its address",
        ),
        (request(Goal.artist_releases, subject=ARTIST, exact=True), "no such option here: exact"),
        (request(Goal.artist_releases, subject=ARTIST, full_tracks="yes"), "full_tracks cannot"),
        (request(Goal.artist_releases, subject=ARTIST, include_groups=()), "include_groups"),
        (request(Goal.artist_releases, subject=ARTIST, include_groups=("ep",)), "include_groups"),
        (request(Goal.saved_albums, depth=Depth.listed, scope="none"), "scope cannot be 'none'"),
        (request(Goal.label_releases, subject=ARTIST, year_from=2001), "both years"),
        (request(Goal.label_releases, subject=ARTIST, year_from=1, year_to=2), "year_from"),
        (
            request(Goal.label_releases, subject=ARTIST, year_from=2005, year_to=2001),
            "after the last",
        ),
    ],
)
def test_a_request_that_does_not_fit_its_goal_is_refused(asked: JobRequest, problem: str) -> None:
    with pytest.raises(InvalidJobError, match=problem):
        complete(asked)


def test_completing_fills_in_the_defaults_and_drops_what_does_not_apply() -> None:
    subjects: Mapping[TaskSource, Subject] = {SPOTIFY: ARTIST, DISCOGS: ARTIST}
    asked = JobRequest(Goal.artist_releases, (SPOTIFY,), "x", subjects, Depth.listed)

    done = complete(asked)

    assert (list(done.subjects), done.depth) == ([SPOTIFY], None)
    assert done.options[SPOTIFY] == {
        "include_groups": tuple(OWN),
        "full_tracks": True,
        "refetch": False,
    }
    assert complete(done) == done


def test_the_goals_describe_a_form_that_can_be_filled_in() -> None:
    values: dict[OptionType, Any] = {
        OptionType.flag: True,
        OptionType.number: 2001,
    }
    for goal, spec in GOALS.items():
        assert spec.subject is None or spec.subject in SubjectKind
        for source, options in spec.sources.items():
            filled = {
                option.name: values.get(option.type)
                or (option.choices[-1:] if option.type is OptionType.choices else option.choices[0])
                for option in options
            }
            key = "https://x.bandcamp.com" if source is TaskSource.bandcamp else "1"
            subject = Subject(key, "n") if spec.subject else None
            asked = request(goal, source, subject, depth=next(iter(spec.depths), None), **filled)
            assert complete(asked).options[source] == filled
