"""The matching as a whole, on small hand-made catalogs."""

import random
from typing import Any

import pytest

from uyecat.domain.labels import (
    normalize_label,
)
from uyecat.domain.normalization import (
    normalize_artist,
    strip_disambiguation,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
    Credit,
    Decision,
    EditionLabel,
    MatchDecision,
    MatchMethod,
    ReleaseType,
    SourceArtist,
    SourceEdition,
    SourceKey,
    SourceLabel,
    SourceMaster,
    SourceSnapshot,
)
from uyemanager.domain.resolution import (
    Resolution,
    resolve,
)

S, D, B = CatalogSource.spotify, CatalogSource.discogs, CatalogSource.bandcamp
T = ReleaseType


def s(key: str) -> SourceKey:
    return SourceKey(S, key)


def d(key: str) -> SourceKey:
    return SourceKey(D, key)


def b(key: str) -> SourceKey:
    return SourceKey(B, key)


class World:
    """Builds a snapshot. An artist's key is given as ``key=name``; a bare name is both."""

    def __init__(self) -> None:
        self.snapshot = SourceSnapshot()

    def artist(self, source: CatalogSource, spec: str) -> Credit:
        key, _, name = spec.partition("=")
        name = strip_disambiguation(name or key)
        entity = SourceKey(source, key)
        self.snapshot.artists[entity] = SourceArtist(
            entity, name, frozenset({normalize_artist(name)})
        )
        return Credit(name, entity)

    def release(
        self,
        source: CatalogSource,
        key: str,
        title: str,
        *artists: str,
        year: int | None = 2007,
        master: int | None = None,
        label: str = "",
        **fields: Any,  # noqa: ANN401
    ) -> SourceKey:
        edition = SourceKey(source, key)
        work = edition
        if source is D:
            work = d(f"master:{master}" if master else f"release:{key}")
        if label:
            label_key = SourceKey(source, normalize_label(label) if source is S else f"L:{label}")
            self.snapshot.labels[label_key] = SourceLabel(
                label_key, label, normalize_label(strip_disambiguation(label))
            )
            fields["labels"] = (EditionLabel(label_key),)
        fields.setdefault("type", T.album)
        self.snapshot.editions[edition] = SourceEdition(
            key=edition,
            work=work,
            title=title,
            year=year,
            credits=tuple(self.artist(source, a) for a in artists),
            **fields,
        )
        return work

    def spotify(self, key: str, title: str, *artists: str, **fields: Any) -> SourceKey:  # noqa: ANN401
        return self.release(S, key, title, *artists, **fields)

    def discogs(self, key: str, title: str, *artists: str, **fields: Any) -> SourceKey:  # noqa: ANN401
        return self.release(D, key, title, *artists, **fields)

    def bandcamp(self, key: str, title: str, *artists: str, **fields: Any) -> SourceKey:  # noqa: ANN401
        return self.release(B, key, title, *artists, **fields)

    def resolve(self, *decisions: MatchDecision) -> Resolution:
        return resolve(self.snapshot, decisions)

    def linked_burial(self) -> World:
        """Spotify and Discogs know one Burial, proven by a barcode."""
        self.spotify("s-proof", "Burial Proof", "b1=Burial", barcodes=("111",))
        self.discogs("900", "Burial Proof", "77=Burial", barcodes=("111",))
        return self


@pytest.fixture
def world() -> World:
    return World()


def pending(result: Resolution, kind: CatalogKind) -> set[frozenset[SourceKey]]:
    return {frozenset((edge.a, edge.b)) for edge in result.pending[kind]}


# -- artists ---------------------------------------------------------------------------------


def test_a_shared_barcode_links_the_edition_the_group_and_the_artist(world: World) -> None:
    world.linked_burial()
    result = world.resolve()
    assert result.releases.same(s("s-proof"), d("900"))
    assert result.groups.same(s("s-proof"), d("release:900"))
    assert result.artists.same(s("b1"), d("77"))
    assert not any(result.pending.values())


def test_a_name_alone_is_pending(world: World) -> None:
    world.spotify("1", "One Thing", "a=Aurora")
    world.discogs("1", "Another Thing", "5=Aurora (2)")
    result = world.resolve()
    assert not result.artists.same(s("a"), d("5"))
    assert [e.method for e in result.pending[CatalogKind.artist]] == [MatchMethod.name]


def test_two_distinctive_titles_link_namesakes_to_the_right_one(world: World) -> None:
    for number, title in enumerate(("Frozen Lake", "Burning Sky")):
        world.spotify(f"s{number}", title, "a=Aurora", year=2010 + number)
        world.discogs(f"{number}", title, "5=Aurora (2)", year=2011 + number)
    world.discogs("9", "Trance Anthem", "6=Aurora", year=1999)
    result = world.resolve()
    assert result.artists.same(s("a"), d("5"))
    assert not result.artists.same(s("a"), d("6"))
    # Discogs says the two Auroras differ, so there is nothing left to ask.
    assert pending(result, CatalogKind.artist) == set()
    # And the artist links the groups in turn.
    assert result.groups.same(s("s0"), d("release:0"))


@pytest.mark.parametrize(
    "titles",
    [
        ("Frozen Lake",),
        ("Frozen Lake", "Greatest Hits"),
        ("Frozen Lake", "Aurora"),
        ("Frozen Lake", "Frozen Lake (Deluxe Edition)"),
        ("Live", "Untitled", "Remixes"),
    ],
)
def test_too_few_distinctive_titles_stay_pending(world: World, titles: tuple[str, ...]) -> None:
    for number, title in enumerate(titles):
        world.spotify(f"s{number}", title, "a=Aurora")
        world.discogs(f"{number}", title, "5=Aurora")
    result = world.resolve()
    assert not result.artists.same(s("a"), d("5"))
    assert pending(result, CatalogKind.artist) == {frozenset((s("a"), d("5")))}


@pytest.mark.parametrize("year", [None, 1980])
def test_titles_without_a_compatible_year_prove_nothing(world: World, year: int | None) -> None:
    for number, title in enumerate(("Frozen Lake", "Burning Sky")):
        world.spotify(f"s{number}", title, "a=Aurora", year=2010)
        world.discogs(f"{number}", title, "5=Aurora", year=year)
    assert not world.resolve().artists.same(s("a"), d("5"))


def test_two_equally_good_namesakes_are_both_pending(world: World) -> None:
    for number, title in enumerate(("Frozen Lake", "Burning Sky")):
        world.spotify(f"s{number}", title, "a=Aurora")
        world.discogs(f"{number}", title, "5=Aurora")
        world.discogs(f"1{number}", title, "6=Aurora (2)")
    result = world.resolve()
    assert pending(result, CatalogKind.artist) == {
        frozenset((s("a"), d("5"))),
        frozenset((s("a"), d("6"))),
    }


def test_two_artists_of_one_source_never_join(world: World) -> None:
    for number, title in enumerate(("Frozen Lake", "Burning Sky")):
        world.spotify(f"s{number}", title, "a=Aurora")
        world.spotify(f"t{number}", title, "b=Aurora")
    assert not world.resolve().artists.same(s("a"), s("b"))


def test_different_names_on_one_release_are_asked_about(world: World) -> None:
    world.spotify("1", "Группа крови", "a=Kino", barcodes=("111",))
    world.discogs("1", "Группа крови", "5=Кино", barcodes=("111",))
    result = world.resolve()
    assert result.groups.same(s("1"), d("release:1"))
    assert not result.artists.same(s("a"), d("5"))
    assert pending(result, CatalogKind.artist) == {frozenset((s("a"), d("5")))}


def test_a_linked_group_links_its_other_artist_and_then_that_artists_groups(world: World) -> None:
    """Needs several rounds: Burial, then the split, then Four Tet, then his single."""
    world.linked_burial()
    world.spotify("split", "Moth Wolf Cub", "b1=Burial", "f1=Four Tet", type=T.short)
    world.discogs("2", "Moth Wolf Cub", "77=Burial", "88=Four Tet", type=T.single)
    world.spotify("solo", "Angel Echoes", "f1=Four Tet", type=T.short, year=2010)
    world.discogs("3", "Angel Echoes", "88=Four Tet", type=T.single, year=2010)
    result = world.resolve()
    assert result.artists.same(s("f1"), d("88"))
    assert result.groups.same(s("solo"), d("release:3"))


# -- barcodes --------------------------------------------------------------------------------


def test_represses_under_one_code_decide_the_group_but_not_the_edition(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial", barcodes=("111",))
    world.discogs("1", "Untrue", "77=Burial", barcodes=("111",), master=5)
    world.discogs("2", "Untrue", "77=Burial", barcodes=("111",), master=5, year=2015)
    result = world.resolve()
    assert result.groups.same(s("1"), d("master:5"))
    assert result.artists.same(s("b1"), d("77"))
    assert len(result.releases.members(s("1"))) == 1
    assert pending(result, CatalogKind.release) == {
        frozenset((s("1"), d("1"))),
        frozenset((s("1"), d("2"))),
    }


def test_a_box_set_sharing_the_code_makes_the_group_uncertain(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial", barcodes=("111",))
    world.discogs("1", "Untrue", "77=Burial", barcodes=("111",), master=5)
    world.discogs("2", "Untrue", "77=Burial", barcodes=("111",), master=6)
    result = world.resolve()
    assert len(result.groups.members(s("1"))) == 1
    assert pending(result, CatalogKind.group) == {
        frozenset((s("1"), d("master:5"))),
        frozenset((s("1"), d("master:6"))),
    }


@pytest.mark.parametrize("title", ["Complete Works", "Untrue (Live)", "Untrue 2"])
def test_a_code_with_a_contradicting_title_is_pending(world: World, title: str) -> None:
    world.spotify("1", "Untrue", "b1=Burial", barcodes=("111",))
    world.discogs("1", title, "77=Burial", barcodes=("111",))
    result = world.resolve()
    assert not result.groups.same(s("1"), d("release:1"))
    assert pending(result, CatalogKind.group) == {frozenset((s("1"), d("release:1")))}


def test_a_compilation_links_by_code_but_its_various_artists_link_nothing(world: World) -> None:
    world.spotify("1", "Night Shift", type=T.compilation, barcodes=("111",))
    world.discogs("1", "Night Shift", type=T.compilation, barcodes=("111",))
    world.spotify("2", "Day Shift", type=T.compilation)
    world.discogs("2", "Day Shift", type=T.compilation)
    result = world.resolve()
    assert result.groups.same(s("1"), d("release:1"))
    assert not result.groups.same(s("2"), d("release:2"))


def test_a_placeholder_code_on_hundreds_of_releases_is_ignored(world: World) -> None:
    for number in range(120):
        world.discogs(str(number), "Same", f"{number}=A{number}", barcodes=("99999999",))
    world.spotify("1", "Same", "a=Nobody Else", barcodes=("99999999",))
    result = world.resolve()
    assert result.pending[CatalogKind.group] == []


# -- groups by artist, title and year ----------------------------------------------------------


@pytest.mark.parametrize("year", [2006, 2007, 2008])
def test_a_linked_artist_title_and_near_year_join(world: World, year: int) -> None:
    world.linked_burial()
    world.spotify("1", "Untrue", "b1=Burial", year=year)
    world.discogs("1", "Untrue", "77=Burial", master=5, year=2007)
    assert world.resolve().groups.same(s("1"), d("master:5"))


@pytest.mark.parametrize(
    "fields", [{"year": 2012}, {"year": None}, {"type": T.unknown}, {"type": T.compilation}]
)
def test_a_doubt_is_pending(world: World, fields: dict[str, Any]) -> None:
    world.linked_burial()
    world.spotify("1", "Untrue", "b1=Burial", **fields)
    world.discogs("1", "Untrue", "77=Burial", master=5, year=2007)
    result = world.resolve()
    assert not result.groups.same(s("1"), d("master:5"))
    assert pending(result, CatalogKind.group) == {frozenset((s("1"), d("master:5")))}


@pytest.mark.parametrize("title", ["Untrue (Live)", "Untrue (Remixes)", "Untrue (Instrumental)"])
def test_another_version_is_neither_joined_nor_asked_about(world: World, title: str) -> None:
    world.linked_burial()
    world.spotify("1", title, "b1=Burial")
    world.discogs("1", "Untrue", "77=Burial", master=5)
    result = world.resolve()
    assert len(result.groups.members(s("1"))) == 1
    assert result.pending[CatalogKind.group] == []


def test_an_album_and_its_title_single_stay_apart(world: World) -> None:
    world.linked_burial()
    world.spotify("album", "Untrue", "b1=Burial")
    world.spotify("single", "Untrue", "b1=Burial", type=T.short)
    world.discogs("1", "Untrue", "77=Burial", master=5)
    world.discogs("2", "Untrue", "77=Burial", master=6, type=T.single)
    result = world.resolve()
    assert result.groups.same(s("album"), d("master:5"))
    assert result.groups.same(s("single"), d("master:6"))
    assert not result.groups.same(s("album"), s("single"))


def test_the_same_title_by_different_artists_stays_apart(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Untrue", "x=Someone Else")
    world.discogs("1", "Untrue", "77=Burial", master=5)
    assert len(world.resolve().groups.members(s("1"))) == 1


def test_a_marked_reissue_joins_the_original_whatever_its_year(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Untrue (Deluxe Edition)", "b1=Burial", year=2020)
    world.discogs("1", "Untrue", "77=Burial", master=5)
    assert world.resolve().groups.same(s("1"), d("master:5"))


def test_self_titled_albums_are_told_apart_by_year(world: World) -> None:
    for year, key in ((1994, "1"), (2001, "2"), (2008, "3")):
        world.spotify(f"s{key}", "Weezer", "w=Weezer", year=year)
        # Every one of them was pressed again in 2016.
        world.discogs(f"{key}", "Weezer", "5=Weezer", master=int(key), year=year)
        world.discogs(f"1{key}", "Weezer", "5=Weezer", master=int(key), year=2016)
    world.spotify("s4", "Weezer (Deluxe Edition)", "w=Weezer", year=2004)
    world.spotify("s5", "Weezer", "w=Weezer", year=2016)
    world.spotify("proof", "Pinkerton", "w=Weezer", year=1996, barcodes=("111",))
    world.discogs("proof", "Pinkerton", "5=Weezer", year=1996, barcodes=("111",))
    result = world.resolve()
    for key in "123":
        assert result.groups.same(s(f"s{key}"), d(f"master:{key}"))
    for unsure in ("s4", "s5"):
        assert len(result.groups.members(s(unsure))) == 1
        assert sum(s(unsure) in pair for pair in pending(result, CatalogKind.group)) == 3


def test_a_reused_title_is_not_an_identity(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Untitled", "b1=Burial", type=T.short)
    world.spotify("2", "Untitled", "b1=Burial", type=T.short)
    world.discogs("1", "Untitled", "77=Burial", type=T.single)
    result = world.resolve()
    assert not result.groups.same(s("1"), s("2"))
    assert not result.groups.same(s("1"), d("release:1"))


def test_a_master_wins_over_an_ungrouped_release_but_two_releases_tie(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Untrue", "b1=Burial")
    world.discogs("1", "Untrue", "77=Burial", master=5)
    world.discogs("2", "Untrue", "77=Burial")
    world.spotify("2", "Street Halo", "b1=Burial", year=2011)
    world.discogs("3", "Street Halo", "77=Burial", year=2011)
    world.discogs("4", "Street Halo", "77=Burial", year=2011)
    result = world.resolve()
    assert result.groups.same(s("1"), d("master:5"))
    assert len(result.groups.members(s("2"))) == 1
    assert len(pending(result, CatalogKind.group)) == 2


def test_collaborations_with_different_partners_stay_apart(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Nova Sound", "b1=Burial", "f=Four Tet")
    world.discogs("1", "Nova Sound", "77=Burial", "88=Thom Yorke")
    world.spotify("2", "Her Revolution", "b1=Burial")
    world.discogs("2", "Her Revolution", "77=Burial", "88=Thom Yorke")
    result = world.resolve()
    assert not result.groups.same(s("1"), d("release:1"))
    assert result.groups.same(s("2"), d("release:2"))


def test_a_single_and_an_ep_do_not_share_one_discogs_work(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Kindred", "b1=Burial", type=T.short)
    world.spotify("2", "Kindred EP", "b1=Burial", type=T.ep)
    world.discogs("1", "Kindred", "77=Burial", type=T.ep)
    result = world.resolve()
    assert result.groups.same(s("2"), d("release:1"))
    assert not result.groups.same(s("1"), s("2"))


def test_spotify_duplicates_share_a_group(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial", year=2007)
    world.spotify("2", "Untrue (Explicit)", "b1=Burial", year=2007)
    world.spotify("3", "Untrue [Clean]", "b1=Burial", year=2008)
    world.spotify("4", "Untrue (Remastered)", "b1=Burial", year=2020)
    world.spotify("5", "Untrue (Live)", "b1=Burial", year=2007)
    world.spotify("6", "Untrue", "b1=Burial", year=2012)
    result = world.resolve()
    group = set(result.groups.members(s("1")))
    assert group == {s("1"), s("2"), s("3")}  # two originals, so whose remaster is 4?
    assert len(result.groups.members(s("6"))) == 1
    assert not any(result.pending.values())


def test_yearly_releases_do_not_chain_into_one(world: World) -> None:
    for year in range(2000, 2006):
        world.spotify(str(year), "Winter Mixtape Story", "b1=Burial", year=year)
    sizes = {len(world.resolve().groups.members(s(str(y)))) for y in range(2000, 2006)}
    assert sizes == {2}


# -- parallel titles ---------------------------------------------------------------------------


@pytest.mark.parametrize("title", ["Lullaby", "Колыбельная", "Wiegenlied"])
def test_a_half_of_a_discogs_parallel_title_is_only_asked_about(world: World, title: str) -> None:
    world.linked_burial()
    world.spotify("1", title, "b1=Burial")
    world.discogs("1", "Колыбельная = Lullaby = Wiegenlied", "77=Burial", master=5)
    result = world.resolve()
    assert not result.groups.same(s("1"), d("master:5"))
    assert not result.releases.same(s("1"), d("1"))
    assert pending(result, CatalogKind.group) == {frozenset((s("1"), d("master:5")))}


def test_releases_sharing_one_generic_half_do_not_merge(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Live", "b1=Burial")
    world.bandcamp("album:2", "Live", "b1=Burial")
    world.discogs("1", "Live = Вживую", "77=Burial", master=5)
    world.discogs("2", "Live = En Directo", "77=Burial", master=6)
    result = world.resolve()
    assert not result.groups.same(d("master:5"), d("master:6"))
    assert not result.groups.same(s("1"), d("master:5"))
    assert not result.groups.same(s("1"), d("master:6"))


def test_only_discogs_titles_are_read_in_halves(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Live = Berlin", "b1=Burial")
    world.discogs("1", "Live = Paris", "77=Burial", master=5)
    assert world.resolve().pending[CatalogKind.group] == []


def test_the_whole_parallel_title_still_joins(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Колыбельная = Lullaby", "b1=Burial")
    world.discogs("1", "Колыбельная = Lullaby", "77=Burial", master=5)
    result = world.resolve()
    assert result.groups.same(s("1"), d("master:5"))
    assert result.pending[CatalogKind.group] == []


@pytest.mark.parametrize(
    ("spotify", "discogs"),
    [
        ("Lullaby", "Колыбельная=Lullaby"),
        ("Lullaby (Live)", "Колыбельная = Lullaby"),
        ("Lullaby", "Колыбельная (Live) = Lullaby"),
        ("Lullaby", "? = Колыбельная"),
    ],
)
def test_a_half_keeps_the_rules_of_a_title(world: World, spotify: str, discogs: str) -> None:
    world.linked_burial()
    world.spotify("1", spotify, "b1=Burial")
    world.discogs("1", discogs, "77=Burial", master=5)
    assert world.resolve().pending[CatalogKind.group] == []


@pytest.mark.parametrize(
    ("spotify", "discogs"),
    [
        (("x=Someone Else",), ("77=Burial",)),
        (("b1=Burial", "x=Somebody"), ("77=Burial", "88=Another")),
    ],
)
def test_a_half_needs_the_same_artists(
    world: World, spotify: tuple[str, ...], discogs: tuple[str, ...]
) -> None:
    world.linked_burial()
    world.spotify("1", "Lullaby", *spotify)
    world.discogs("1", "Колыбельная = Lullaby", *discogs, master=5)
    assert world.resolve().pending[CatalogKind.group] == []


def test_a_decision_about_a_half_match_wins(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Lullaby", "b1=Burial")
    world.discogs("1", "Колыбельная = Lullaby", "77=Burial", master=5)
    pair = CatalogKind.group, s("1"), d("master:5")

    rejected = world.resolve(decide(*pair, Decision.reject))
    confirmed = world.resolve(decide(*pair, Decision.confirm))

    assert rejected.pending[CatalogKind.group] == []
    assert confirmed.groups.same(s("1"), d("master:5"))
    assert confirmed.pending[CatalogKind.group] == []


# -- labels ----------------------------------------------------------------------------------


def test_a_label_needs_a_shared_release(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial", barcodes=("111",), label="Hyperdub Records")
    world.discogs("1", "Untrue", "77=Burial", barcodes=("111",), label="Hyperdub (2)")
    world.spotify("2", "Other", "x=X", label="Warp")
    world.discogs("2", "Different", "9=Y", label="Warp")
    result = world.resolve()
    assert result.labels.same(s("hyperdub"), d("L:Hyperdub (2)"))
    assert not result.labels.same(s("warp"), d("L:Warp"))
    assert pending(result, CatalogKind.label) == {frozenset((s("warp"), d("L:Warp")))}


def test_two_labels_of_one_name_on_a_group_are_pending(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial", barcodes=("111",), label="Warp")
    world.discogs("1", "Untrue", "77=Burial", barcodes=("111",), label="Warp", master=5)
    world.discogs("2", "Untrue", "77=Burial", label="Warp Records", master=5)
    result = world.resolve()
    assert len(result.labels.members(s("warp"))) == 1
    assert len(result.pending[CatalogKind.label]) == 2


# -- Bandcamp ----------------------------------------------------------------------------------


def test_one_artist_under_two_bandcamp_sellers_joins_by_titles(world: World) -> None:
    for number, title in enumerate(("Frozen Lake", "Burning Sky")):
        world.bandcamp(f"album:{number}", title, "1:aurora=Aurora")
        world.bandcamp(f"album:1{number}", title, "2:aurora=Aurora")
        world.spotify(f"s{number}", title, "a=Aurora")
    world.bandcamp("album:9", "Something Else", "3:aurora=Aurora")
    result = world.resolve()
    assert set(result.artists.members(s("a"))) == {s("a"), b("1:aurora"), b("2:aurora")}
    assert set(result.groups.members(s("s0"))) == {s("s0"), b("album:0"), b("album:10")}
    assert pending(result, CatalogKind.artist) == {frozenset((s("a"), b("3:aurora")))}


def test_an_undated_bandcamp_copy_is_asked_about(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial", barcodes=("111",))
    world.bandcamp("album:1", "Untrue", "1:burial=Burial", barcodes=("111",))
    world.spotify("2", "Street Halo", "b1=Burial")
    world.bandcamp("album:2", "Street Halo", "1:burial=Burial", year=None)
    result = world.resolve()
    assert result.releases.same(s("1"), b("album:1"))
    assert pending(result, CatalogKind.group) == {frozenset((s("2"), b("album:2")))}


# -- decisions ---------------------------------------------------------------------------------


def decide(kind: CatalogKind, a: SourceKey, b_: SourceKey, decision: Decision) -> MatchDecision:
    return MatchDecision.of(kind, a, b_, decision)


def test_a_rejected_pair_stays_apart_despite_a_barcode(world: World) -> None:
    world.linked_burial()
    result = world.resolve(
        decide(CatalogKind.artist, s("b1"), d("77"), Decision.reject),
        decide(CatalogKind.group, d("release:900"), s("s-proof"), Decision.reject),
    )
    assert not result.artists.same(s("b1"), d("77"))
    assert not result.groups.same(s("s-proof"), d("release:900"))
    assert not any(result.pending.values())


def test_a_confirmed_artist_links_groups(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial")
    world.discogs("1", "Untrue", "77=Burial", master=5)
    assert len(world.resolve().groups.members(s("1"))) == 1
    result = world.resolve(decide(CatalogKind.artist, s("b1"), d("77"), Decision.confirm))
    assert result.groups.same(s("1"), d("master:5"))


def test_a_confirmed_edition_confirms_its_group(world: World) -> None:
    world.spotify("1", "Untrue", "b1=Burial")
    world.discogs("1", "Completely Different", "5=Z", master=5)
    result = world.resolve(decide(CatalogKind.release, s("1"), d("1"), Decision.confirm))
    assert result.releases.same(s("1"), d("1"))
    assert result.groups.same(s("1"), d("master:5"))


def test_contradicting_and_unknown_decisions_are_counted(world: World) -> None:
    world.linked_burial()
    result = world.resolve(
        decide(CatalogKind.release, s("s-proof"), d("900"), Decision.confirm),
        decide(CatalogKind.group, s("s-proof"), d("release:900"), Decision.reject),
        decide(CatalogKind.artist, s("gone"), d("77"), Decision.confirm),
    )
    assert not result.releases.same(s("s-proof"), d("900"))
    assert (result.decision_conflicts, result.decisions_unmatched) == (1, 1)


# -- the whole ---------------------------------------------------------------------------------


def test_an_empty_catalog_resolves() -> None:
    assert not any(resolve(SourceSnapshot()).pending.values())


def test_a_master_without_a_title_borrows_one_and_lends_its_year(world: World) -> None:
    world.linked_burial()
    world.spotify("1", "Untrue", "b1=Burial", year=2007)
    world.discogs("1", "Untrue", "77=Burial", master=5, year=None)
    world.snapshot.masters[d("master:5")] = SourceMaster("", 2007)
    assert world.resolve().groups.same(s("1"), d("master:5"))


def test_the_result_does_not_depend_on_the_order_of_rows() -> None:
    world = World().linked_burial()
    names = ("Aurora", "Burial", "Weezer")
    titles = (
        "Frozen Lake",
        "Burning Sky",
        "Untrue",
        "Weezer",
        "Night Songs (Deluxe)",
        "Night Songs",
    )
    picker = random.Random(7)  # noqa: S311
    for number in range(150):
        source = picker.choice((S, D, B))
        name = picker.choice(names)
        world.release(
            source,
            f"album:{number}" if source is B else str(number),
            picker.choice(titles),
            f"{name}{picker.randrange(2)}={name}",
            year=picker.choice((None, 2000, 2001, 2002, 2010)),
            type=picker.choice((T.album, T.short, T.ep, T.unknown)),
            barcodes=picker.choice(((), (), (str(picker.randrange(20)),))),
            label=picker.choice(("", "Warp", "Warp Records")),
            **({"master": picker.choice((None, 1, 2, 3))} if source is D else {}),
        )

    def outcome() -> list[object]:
        result = world.resolve()
        return [
            (kind, result.clusters(kind).joined(), result.pending[kind]) for kind in CatalogKind
        ]

    expected = outcome()
    for _ in range(5):
        for mapping in (world.snapshot.artists, world.snapshot.editions, world.snapshot.labels):
            items = list(mapping.items())
            picker.shuffle(items)
            mapping.clear()
            mapping.update(items)  # type: ignore[arg-type]
        assert outcome() == expected
