"""Merging the versions of an entity that a page of payloads carries."""

from dataclasses import replace

from uyecat.domain.harvest import (
    Derived,
    merge,
)
from uyecat.domain.models import (
    AlbumTrackLink,
    ArtistCredit,
    ExternalIds,
    Track,
)
from uyecat_tests.factories import (
    make_album,
    make_artist,
    make_artist_credit,
    make_track,
    sid,
)


def simplified(name: str, *fields: str, artists: tuple[ArtistCredit, ...] = ()) -> Track:
    return make_track(
        name=name,
        artists=artists,
        available_markets=(),
        external_ids=ExternalIds(),
        present_fields=frozenset({"name", *fields}),
    )


def test_the_newest_version_of_an_entity_wins_whole() -> None:
    newest = make_artist(name="new", genres=(), images=())

    merged = merge([Derived(artists=[make_artist()]), Derived(artists=[newest])])

    assert merged.artists == [newest]


def test_a_simplified_album_is_kept_beside_an_older_full_one() -> None:
    full, stub = make_album(), make_album(name="renamed", label=None)

    merged = merge([Derived(albums=[full]), Derived(album_stubs=[stub])])

    assert (merged.albums, merged.album_stubs) == ([full], [stub])


def test_a_full_album_replaces_an_older_simplified_one() -> None:
    full, stub = make_album(), make_album(name="renamed", label=None)

    merged = merge([Derived(album_stubs=[stub]), Derived(albums=[full])])

    assert (merged.albums, merged.album_stubs) == ([full], [])


def test_a_track_keeps_what_its_newest_version_does_not_carry() -> None:
    guest = make_artist_credit()
    full = make_track(name="old", popularity=5, duration_ms=100)
    newest = simplified("new", "artists", artists=(guest,))

    (track,) = merge([Derived(tracks=[full]), Derived(tracks=[newest])]).tracks

    assert track.name == "new"
    assert track.artists == (guest,)
    assert (track.popularity, track.duration_ms) == (5, 100)
    assert track.available_markets == full.available_markets
    assert track.external_ids.isrc == full.external_ids.isrc


def test_every_album_of_a_track_is_kept_with_its_own_number() -> None:
    first = make_track(album_source_id=sid("a"), disc_number=2, track_number=7)
    unnumbered = replace(simplified("newest"), album_source_id=sid("b"))

    merged = merge([Derived(tracks=[first]), Derived(tracks=[unnumbered])])

    (track,) = merged.tracks
    assert (track.album_source_id, track.track_number) == (sid("b"), 7)
    assert merged.album_tracks == [
        AlbumTrackLink(sid("a"), track.source_id, 2, 7),
        AlbumTrackLink(sid("b"), track.source_id, None, None),
    ]


def test_a_field_no_version_carries_stays_unknown() -> None:
    parts = [
        Derived(tracks=[simplified("old", "duration_ms")]),
        Derived(tracks=[simplified("new")]),
    ]

    (track,) = merge(parts).tracks

    assert track.present_fields == frozenset({"name", "duration_ms"})
