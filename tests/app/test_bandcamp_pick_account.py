"""Which search hit stands for the name the user typed."""

import pytest

from uyecat.app.scrape_bandcamp import _pick_account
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
    hit = _pick_account(name, hits, prefer_label=prefer_label, exact=exact)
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
