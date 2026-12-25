from uyemanager.app.catalog_content import (
    assign_ids,
)
from uyemanager.domain.catalog import (
    CatalogSource,
    SourceKey,
)


def keys(text: str) -> list[SourceKey]:
    return [SourceKey(CatalogSource.spotify, letter) for letter in text]


def previous(**ids: int) -> dict[SourceKey, int]:
    return {SourceKey(CatalogSource.spotify, key): value for key, value in ids.items()}


def test_unchanged_and_grown_clusters_keep_their_ids() -> None:
    assert assign_ids([keys("ab"), keys("cx"), keys("y")], previous(a=7, b=7, c=3)) == [7, 3, None]


def test_a_merge_keeps_the_id_with_most_members_then_the_lowest() -> None:
    assert assign_ids([keys("abc")], previous(a=1, b=2, c=2)) == [2]
    assert assign_ids([keys("ab")], previous(a=9, b=4)) == [4]


def test_a_split_keeps_the_id_on_the_larger_then_the_first_part() -> None:
    assert assign_ids([keys("a"), keys("bc")], previous(a=1, b=1, c=1)) == [None, 1]
    assert assign_ids([keys("a"), keys("b")], previous(a=1, b=1)) == [1, None]


def test_a_member_moving_between_clusters_steals_no_id() -> None:
    ids = assign_ids([keys("ab"), keys("cd")], previous(a=1, b=1, c=1, d=2))
    assert ids == [1, 2]
