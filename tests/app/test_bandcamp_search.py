"""Which search hits are followed for the name the user typed, and how they are kept."""

import pytest

from uyecat.app.bandcamp_search import (
    artist_match,
    external_hit,
    pick_account,
    search_hit_dict,
    search_hit_from_dict,
)
from uyecat.domain.bandcamp import BandcampEntityType, BandcampSearchHit


def account(hit_id: int, name: str, *, is_label: bool = False) -> BandcampSearchHit:
    return BandcampSearchHit(
        BandcampEntityType.account, hit_id, name, f"https://{hit_id}.test", is_label=is_label
    )


def picked(
    name: str,
    hits: list[BandcampSearchHit],
    *,
    prefer_label: bool = False,
    exact: bool = False,
) -> int | None:
    hit = pick_account(name, hits, prefer_label=prefer_label, exact=exact)
    return hit.id if hit else None


def test_no_matching_name_picks_nothing() -> None:
    assert picked("Autechre", [account(1, "Somebody Else")]) is None


def test_a_name_that_normalizes_to_nothing_does_not_match_everything() -> None:
    assert picked("Autechre", [account(1, "!!!")]) is None


def test_a_searched_name_that_normalizes_to_nothing_is_compared_as_typed() -> None:
    hits = [account(1, "???"), account(2, "Chk Chk Chk"), account(3, " !!! ")]

    assert picked("!!!", hits) == 3
    assert picked("!!!", hits, exact=True) == 3


@pytest.mark.parametrize(("prefer_label", "expected"), [(True, 2), (False, 1)])
def test_the_kind_asked_for_is_preferred(prefer_label: bool, expected: int) -> None:
    hits = [account(1, "Amplify"), account(2, "Amplify", is_label=True)]

    assert picked("Amplify", hits, prefer_label=prefer_label) == expected


def test_the_kind_asked_for_is_not_required() -> None:
    assert picked("Amplify 2020", [account(1, "AMPLIFY 2020")], prefer_label=True) == 1


def test_an_exact_name_beats_a_containing_one_whatever_its_kind() -> None:
    hits = [account(1, "Amplify Records", is_label=True), account(2, "Amplify")]

    assert picked("Amplify", hits, prefer_label=True) == 2


def test_a_containing_name_is_refused_when_exact_is_required() -> None:
    assert picked("Amplify", [account(1, "Amplify Records")], exact=True) is None


@pytest.mark.parametrize(
    ("name", "account_name", "expected"),
    [
        ("Amplify", "Amplify Records", 1),
        ("Amplify Records", "Amplify", 1),
        ("Autechre", "Au", None),
        ("Au", "Autechre", None),
        ("Air", "Airhead", None),
        ("Black Dog", "Black Sheep Dog", None),
        ("Кино", "Группа Кино", 1),
        ("Кино", "Киноклуб", None),
    ],
)
def test_a_containing_name_is_made_of_whole_words(
    name: str, account_name: str, expected: int | None
) -> None:
    assert picked(name, [account(1, account_name)]) == expected


def release(
    *,
    kind: BandcampEntityType = BandcampEntityType.album,
    name: str = "Record",
    account_name: str = "Somebody",
    album_name: str = "",
    account_id: int | None = 7,
    album_id: int | None = None,
    url: str = "https://x.test/album/record",
) -> BandcampSearchHit:
    return BandcampSearchHit(
        kind,
        1,
        name,
        url,
        account_id=account_id,
        account_name=account_name,
        album_id=album_id,
        album_name=album_name,
    )


@pytest.mark.parametrize(
    ("hit", "expected"),
    [
        (release(account_name="AUTECHRE"), "main"),
        (release(account_name="Autechre & Hafler Trio"), "collaboration"),
        (release(name="Remix of Autechre"), "feature"),
        (release(album_name="Autechre Tribute"), "feature"),
        (release(), None),
    ],
)
def test_how_a_hit_names_the_artist(hit: BandcampSearchHit, expected: str | None) -> None:
    assert artist_match("Autechre", hit) == expected


@pytest.mark.parametrize(
    ("name", "account_name", "expected"),
    [
        ("Air", "Air & Friend", "collaboration"),
        ("Air", "Friend, Air", "collaboration"),
        ("Air", "Friend x Air", "collaboration"),
        ("Air", "Friend VS. Air", "collaboration"),
        ("Air", "Friend ft Air", "collaboration"),
        ("Air", "Friend (feat. Air)", "collaboration"),
        ("Air", "Air [featuring Friend]", "collaboration"),
        ("Air", "Air Traffic Controller", None),
        ("Air", "Airhead", None),
        ("Air", "Fairmont", None),
        ("Air", "Air (UK)", None),
        ("Malcolm", "Malcolm X", None),
        ("Malcolm X", "Malcolm X & Friend", "collaboration"),
        ("Simon & Garfunkel", "Simon & Garfunkel, Friend", "collaboration"),
        ("Simon & Garfunkel", "Simon and Garfunkel", "main"),
        ("Simon & Garfunkel", "Garfunkel & Simon", None),
        ("Кино", "Алиса / Кино", "collaboration"),
        ("Кино", "Киноклуб", None),
        ("!!!", "!!! + Friend", "collaboration"),
    ],
)
def test_which_credits_are_collaborations(
    name: str, account_name: str, expected: str | None
) -> None:
    assert artist_match(name, release(account_name=account_name)) == expected


@pytest.mark.parametrize(
    ("hit", "expected"),
    [
        (release(name="Air (Remix)"), "feature"),
        (release(album_name="Songs for Air"), "feature"),
        (release(name="Airhead"), None),
    ],
)
def test_a_feature_is_whole_words_of_a_title(hit: BandcampSearchHit, expected: str | None) -> None:
    assert artist_match("Air", hit) == expected


def test_a_feature_does_not_span_the_track_and_album_titles() -> None:
    assert artist_match("Bel Air", release(name="Bel", album_name="Air Songs")) is None


def test_a_blank_name_matches_no_release() -> None:
    assert artist_match(" ", release(account_name="")) is None


def followed(
    hit: BandcampSearchHit,
    *,
    kind: BandcampEntityType = BandcampEntityType.album,
    strict: bool = False,
    with_features: bool = False,
) -> bool:
    return external_hit("Autechre", kind, hit, 100, strict=strict, with_features=with_features)


@pytest.mark.parametrize(
    ("hit", "strict", "with_features", "expected"),
    [
        (release(account_name="Autechre"), True, False, True),
        (release(account_name="Autechre & Friend"), False, False, True),
        (release(account_name="Autechre & Friend"), True, False, False),
        (release(name="Autechre Remix"), False, False, False),
        (release(name="Autechre Remix"), False, True, True),
        (release(), False, True, False),
    ],
)
def test_which_matches_are_followed(
    hit: BandcampSearchHit, strict: bool, with_features: bool, expected: bool
) -> None:
    assert followed(hit, strict=strict, with_features=with_features) is expected


@pytest.mark.parametrize(
    "hit",
    [
        release(account_name="Autechre", account_id=100),
        release(account_name="Autechre", url=""),
        release(account_name="Autechre", kind=BandcampEntityType.track),
    ],
)
def test_own_unreachable_and_other_kind_hits_are_left_out(hit: BandcampSearchHit) -> None:
    assert not followed(hit)


def test_only_a_standalone_track_is_followed() -> None:
    track = BandcampEntityType.track
    alone = release(kind=track, account_name="Autechre")
    on_album = release(kind=track, account_name="Autechre", album_id=5)
    on_album_without_id = release(
        kind=track, account_name="Autechre", album_name="Album"
    )

    assert followed(alone, kind=track)
    assert not followed(on_album, kind=track)
    assert not followed(on_album_without_id, kind=track)


def test_a_hit_survives_being_stored_with_its_task() -> None:
    hit = BandcampSearchHit(
        BandcampEntityType.track,
        3,
        "Track",
        "https://x.test/track/t",
        account_id=4,
        account_name="Artist",
        album_id=5,
        album_name="Album",
        is_label=True,
        location="Sheffield",
    )

    assert search_hit_from_dict(search_hit_dict(hit)) == hit


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "album",
        {},
        {"kind": "album"},
        {"id": 1},
        {"kind": "nonsense", "id": 1},
        {"kind": "album", "id": "x"},
        {"kind": "album", "id": None},
    ],
)
def test_a_malformed_stored_hit_is_dropped(raw: object) -> None:
    assert search_hit_from_dict(raw) is None


def test_missing_optional_fields_of_a_stored_hit_read_as_empty() -> None:
    raw = {"kind": "album", "id": "1", "account_id": "4", "name": None}

    assert search_hit_from_dict(raw) == BandcampSearchHit(BandcampEntityType.album, 1)
