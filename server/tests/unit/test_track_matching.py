import itertools
import random
from collections.abc import Sequence

import pytest

from uyemanager.domain.catalog import (
    CatalogSource,
    MatchMethod,
    SourceKey,
)
from uyemanager.domain.track_matching import (
    TrackRecord,
    match_tracks,
    normalize_isrc,
)

CODE = "USAQB0500264"
OTHER_CODE = "GBAYE9700001"


def key(name: str) -> SourceKey:
    """Read "s1" as a Spotify track and "b1" as a Bandcamp one."""
    source = CatalogSource.spotify if name[0] == "s" else CatalogSource.bandcamp
    return SourceKey(source, name)


def track(
    name: str,
    title: str = "Archangel",
    duration_ms: int | None = 238_000,
    isrc: str | None = None,
    *,
    artist: str = "Burial",
    explicit: bool = False,
) -> TrackRecord:
    return TrackRecord.of(
        key(name), title, artist, duration_ms=duration_ms, isrc=isrc, explicit=explicit
    )


def recordings(tracks: Sequence[TrackRecord]) -> list[str]:
    """Return clusters of two or more as "b1 s1", after checking that input order is irrelevant."""
    found = {
        tuple(" ".join(k.key for k in cluster) for cluster in match_tracks(order).joined())
        for order in itertools.permutations(tracks)
    }
    assert len(found) == 1
    return list(found.pop())


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (CODE, CODE),
        ("US-AQB-05-00264", CODE),
        (" us aqb 05 00264 ", CODE),
        ("GBK3W0500264", "GBK3W0500264"),
        (None, None),
        ("", None),
        ("USAQB050026", None),
        ("USAQB05002644", None),
        ("1SAQB0500264", None),
        ("USAQB05O0264", None),
        ("USAQB050026\u0664", None),
    ],
)
def test_normalize_isrc(value: str | None, expected: str | None) -> None:
    assert normalize_isrc(value) == expected


def test_a_track_listed_twice_is_one_track() -> None:
    assert recordings([track("s1"), track("s1")]) == []


# -- ISRC ------------------------------------------------------------------------------------


def test_one_isrc_joins_different_spellings_and_close_durations() -> None:
    tracks = [
        track("s1", isrc=CODE),
        track("s2", "Archangel (feat. Someone)", 248_000, "US-AQB-05-00264"),
    ]
    assert recordings(tracks) == ["s1 s2"]
    reason = match_tracks(tracks).reason(key("s1"))
    assert reason is not None
    assert reason.method is MatchMethod.isrc


@pytest.mark.parametrize(
    ("title", "duration_ms"),
    [
        ("Archangel", 248_001),
        ("Near Dark", 238_000),
        ("Archangel (Live)", 238_000),
        ("Archangel (Boxcutter Remix)", 238_000),
        ("", 238_000),
    ],
)
def test_one_isrc_is_not_enough_against_other_evidence(title: str, duration_ms: int) -> None:
    assert recordings([track("s1", isrc=CODE), track("s2", title, duration_ms, CODE)]) == []


def test_one_isrc_joins_a_remaster() -> None:
    remaster = track("s2", "Archangel - 2015 Remaster", 238_500, CODE)
    assert recordings([track("s1", isrc=CODE), remaster]) == ["s1 s2"]


def test_a_malformed_isrc_counts_as_none() -> None:
    assert recordings([track("s1", isrc=CODE), track("s2", isrc="unknown")]) == ["s1 s2"]


# -- title, Spotify to Spotify ----------------------------------------------------------------


def test_equal_title_and_duration_join_without_codes() -> None:
    tracks = [track("s1"), track("s2", "ARCHANGEL"), track("s3", isrc=CODE)]
    assert recordings(tracks) == ["s1 s2 s3"]
    reason = match_tracks(tracks).reason(key("s1"))
    assert reason is not None
    assert reason.method is MatchMethod.artist_title_duration


@pytest.mark.parametrize(
    "other",
    [
        track("s2", duration_ms=238_001),
        track("s2", "Archangel - 2015 Remaster"),
        track("s2", "Archangel (Live)"),
        track("s2", "Archangel (Boxcutter Remix)"),
        track("s2", explicit=True),
        track("s2", "Near Dark"),
        track("s2", artist="Various Artists"),
    ],
    ids=["duration", "remaster", "live", "remix", "explicit", "title", "placeholder"],
)
def test_any_difference_keeps_spotify_tracks_apart(other: TrackRecord) -> None:
    assert recordings([track("s1"), other]) == []


@pytest.mark.parametrize(
    "title", ["Archangel - 2015 Remaster", "Archangel (Live)", "Archangel (Boxcutter Remix)"]
)
def test_copies_of_one_version_join_each_other(title: str) -> None:
    tracks = [track("s1"), track("s2"), track("s3", title), track("s4", title)]
    assert recordings(tracks) == ["s1 s2", "s3 s4"]


def test_two_codes_keep_uncoded_copies_to_themselves() -> None:
    tracks = [track("s1", isrc=CODE), track("s2", isrc=OTHER_CODE), track("s3"), track("s4")]
    assert recordings(tracks) == ["s3 s4"]


def test_uncoded_copies_of_different_lengths_meet_through_one_code() -> None:
    tracks = [
        track("s1", isrc=CODE),
        track("s2", duration_ms=238_700, isrc=CODE),
        track("s3"),
        track("s4", duration_ms=238_700),
    ]
    assert recordings(tracks) == ["s1 s2 s3 s4"]


# -- missing data ----------------------------------------------------------------------------


@pytest.mark.parametrize("missing", [None, 0])
def test_without_a_duration_only_the_isrc_joins(missing: int | None) -> None:
    assert recordings([track("s1", duration_ms=missing), track("s2", duration_ms=missing)]) == []
    assert recordings([track("s1", duration_ms=missing), track("s2"), track("b1")]) == ["b1 s2"]
    coded = track("s1", duration_ms=missing, isrc=CODE)
    assert recordings([coded, track("s2", isrc=CODE)]) == ["s1 s2"]
    assert recordings([coded, track("s2", duration_ms=missing, isrc=CODE)]) == ["s1 s2"]
    assert recordings([coded, track("s2", "Archangel (Live)", missing, CODE)]) == []


def test_a_track_without_a_duration_does_not_bridge_two_recordings() -> None:
    tracks = [
        track("s1", isrc=CODE),
        track("s2", duration_ms=300_000, isrc=CODE),
        track("s3", duration_ms=None, isrc=CODE),
    ]
    assert recordings(tracks) == []


@pytest.mark.parametrize("artist", ["Various Artists", "VA", "Unknown Artist", ""])
def test_a_placeholder_artist_joins_by_isrc_only(artist: str) -> None:
    assert recordings([track(n, artist=artist) for n in ("s1", "s2", "b1")]) == []
    assert recordings([track(n, isrc=CODE, artist=artist) for n in ("s1", "s2")]) == ["s1 s2"]


def test_an_empty_title_matches_nothing() -> None:
    assert recordings([track("s1", ""), track("s2", "")]) == []


# -- Bandcamp --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("duration_ms", "expected"), [(240_000, ["b1 s1 s2"]), (240_001, ["s1 s2"])]
)
def test_bandcamp_joins_the_only_recording_within_two_seconds(
    duration_ms: int, expected: list[str]
) -> None:
    copies = [track("s1", duration_ms=duration_ms), track("s2", duration_ms=duration_ms)]
    assert recordings([*copies, track("b1"), track("s3", "Near Dark")]) == expected


def test_bandcamp_joins_nothing_when_two_recordings_fit() -> None:
    assert recordings([track("s1"), track("s2", duration_ms=239_500), track("b1")]) == []
    coded = [track("s1", isrc=CODE), track("s2", isrc=OTHER_CODE)]
    assert recordings([*coded, track("b1")]) == []


@pytest.mark.parametrize(
    "title", ["Archangel - 2015 Remaster", "Archangel (Live)", "Archangel (Boxcutter Remix)"]
)
def test_bandcamp_compares_the_version(title: str) -> None:
    assert recordings([track("s1", title), track("b1")]) == []
    assert recordings([track("s1", title), track("b1", title)]) == ["b1 s1"]


@pytest.mark.parametrize("title", ["Intro", "Untitled", "Burial", "Part 2"])
def test_bandcamp_needs_a_distinctive_title(title: str) -> None:
    assert recordings([track("s1", title), track("b1", title)]) == []


def test_bandcamp_tracks_meet_only_on_a_spotify_recording() -> None:
    assert recordings([track("b1"), track("b2")]) == []
    assert recordings([track("b1"), track("b2"), track("s1")]) == ["b1 b2 s1"]


def test_bandcamp_code_must_not_contradict() -> None:
    assert recordings([track("b1", isrc=OTHER_CODE), track("s1", isrc=CODE)]) == []
    assert recordings([track("b1", isrc=OTHER_CODE), track("s1")]) == ["b1 s1"]


def test_bandcamp_does_not_bridge_two_spotify_recordings() -> None:
    placed = [track("s1", duration_ms=243_000, isrc=CODE), track("b1", isrc=CODE)]
    assert recordings([*placed, track("s2")]) == ["b1 s1"]
    pair = [track("b1", isrc=CODE), track("b2", duration_ms=243_000, isrc=CODE)]
    assert recordings([*pair, track("s1"), track("s2", duration_ms=243_000)]) == ["b1 b2"]


def test_without_a_code_or_a_duration_in_common_nothing_is_joined() -> None:
    """The build relies on it: such Spotify tracks are never read (``_PLACE_ALONE``)."""
    rng = random.Random(1)  # noqa: S311  (not a secret)
    joined = 0
    for _ in range(300):
        tracks = [
            track(
                f"s{number}",
                rng.choice(("Archangel", "Archangel (Remix)", "Raver")),
                rng.choice((None, 238_000, 238_500, 239_000, 240_000)),
                rng.choice((None, None, CODE, "GB-AYE-97-00001", OTHER_CODE)),
                explicit=rng.random() < 0.2,
            )
            for number in range(6)
        ]
        found = {key for cluster in match_tracks(tracks).joined() for key in cluster}
        joined += len(found)
        for one in tracks:
            others = [other for other in tracks if other is not one]
            in_common = any(
                (one.isrc and one.isrc == other.isrc)
                or (one.duration_ms and one.duration_ms == other.duration_ms)
                for other in others
            )
            assert in_common or one.key not in found
    assert joined
