import itertools

from uyemanager.domain.catalog import (
    CatalogSource,
    MatchMethod,
    SourceKey,
)
from uyemanager.domain.clustering import (
    Clusters,
    Edge,
)

S1, S2 = (SourceKey(CatalogSource.spotify, k) for k in "12")
D1, D2 = (SourceKey(CatalogSource.discogs, k) for k in "12")
B1 = SourceKey(CatalogSource.bandcamp, "1")


def edge(a: SourceKey, b: SourceKey, method: MatchMethod = MatchMethod.barcode) -> Edge:
    return Edge(*sorted((a, b)), method)  # type: ignore[call-arg, arg-type]


def test_an_ambiguous_component_joins_nothing_in_any_order() -> None:
    edges = [edge(S1, D1), edge(S1, D2), edge(S2, B1)]
    for order in itertools.permutations(edges):
        clusters = Clusters({CatalogSource.discogs})
        assert clusters.merge(order) == 1
        assert not clusters.same(S1, D1)
        assert not clusters.same(S1, D2)
        assert clusters.same(S2, B1)


def test_a_settled_question_does_not_spoil_later_edges() -> None:
    clusters = Clusters({CatalogSource.discogs})
    clusters.merge([edge(S1, D1)])
    # S1-D2 is impossible by now; S1-B1 is not its business.
    assert clusters.merge([edge(S1, D2), edge(S1, B1)]) == 1
    assert clusters.same(B1, D1)


def test_a_rejected_pair_is_kept_apart_even_indirectly() -> None:
    clusters = Clusters()
    clusters.reject(S1, D1)
    clusters.merge([edge(S1, B1), edge(B1, D1)])
    assert not clusters.same(S1, D1)
    assert clusters.merge([edge(S1, B1)]) == 1
    assert not clusters.can_join(B1, D1)
    assert not clusters.confirm(B1, D1)


def test_confirmation_overrides_exclusivity() -> None:
    clusters = Clusters({CatalogSource.discogs})
    assert clusters.confirm(D1, D2)
    # Two confirmed Discogs entities are one cluster, so a third source may still join.
    assert clusters.merge([edge(S1, D1)]) == 1
    assert len(clusters.members(S1)) == 3


def test_different_tags_never_share_a_cluster() -> None:
    edges = [edge(S1, B1), edge(S2, B1)]
    for order in itertools.permutations(edges):
        assert Clusters(tags={S1: "x", S2: "y"}).merge(order) == 0
        assert Clusters(tags={S1: "x", S2: "x"}).merge(order) == 2
    clusters = Clusters(tags={S1: "x", S2: "y"})
    assert clusters.merge([edge(S1, B1)]) == 1
    # The tag now holds for the whole cluster.
    assert not clusters.can_join(B1, S2)


def test_confirmation_overrides_tags() -> None:
    clusters = Clusters(tags={S1: "x", S2: "y", D1: "x"})
    assert clusters.confirm(S1, S2)
    assert clusters.can_join(S1, B1)
    assert not clusters.can_join(S1, D1)


def test_the_strongest_reason_is_kept() -> None:
    clusters = Clusters()
    clusters.merge([edge(S1, D1, MatchMethod.artist_title_year), edge(S1, D1)])
    reason = clusters.reason(S1)
    assert reason is not None
    assert reason.method is MatchMethod.barcode
    assert clusters.reason(S2) is None
