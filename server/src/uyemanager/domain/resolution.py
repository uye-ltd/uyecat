"""Deciding which source records are the same artist, label, group and edition. Pure.

Order of work, each step using only what the earlier ones decided:

1. The user's decisions: rejections become constraints, confirmations are joined.
2. Groups by barcode.
3. Repeat until a round joins nothing:
   a. artists credited on one group under compatible names;
   b. artists of one name sharing at least two distinctive titles with compatible years;
   c. groups with a linked artist, the same title and a compatible year, type and version.
4. Labels of one name that meet on a group.
5. Editions by barcode, within a group.

Parts of a Discogs "Original = Translation" title join nothing: after step 3 they only add
suggestions.

Step 3 is where artists and groups depend on each other: a linked artist links groups, and a
linked group links its other artists. Every round but the last removes at least one cluster, so
it ends. Every rule is applied to the whole state as one batch (``Clusters.merge``), so the
result does not depend on the order of the input.

Nothing is compared all against all. Candidates meet in buckets: one barcode, one artist name,
one (linked artist, title). Buckets that would still be large are capped by the constants below.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import Final

from uyecat.domain.normalization import (
    normalize_artist,
)
from uyemanager.domain.catalog import (
    CONFIDENCE,
    SOURCE_PRIORITY,
    CatalogKind,
    CatalogSource,
    Decision,
    MatchDecision,
    MatchMethod,
    ReleaseType,
    SourceEdition,
    SourceKey,
    SourceSnapshot,
)
from uyemanager.domain.clustering import (
    Clusters,
    Edge,
)
from uyemanager.domain.matching import (
    MIN_SHARED_TITLES,
    YEAR_TOLERANCE,
    Verdict,
    Work,
    YearFit,
    identifies_work,
    is_distinctive,
    is_self_titled,
    names_compatible,
    titles_agree_loosely,
    types_agree,
    years_agree,
)
from uyemanager.domain.versions import (
    parallel_titles,
    parse_title,
)

# A code on more releases than this is a placeholder, not a barcode.
MAX_BARCODE_BUCKET: Final = 100
# Releases of one title by artists of one name; more than this is a generic title.
MAX_TITLE_BUCKET: Final = 200
# Name-only suggestions per entity. A very common name is not reviewable as a full product.
MAX_NAME_SUGGESTIONS: Final = 10

_SHORT_TYPES: Final = frozenset({ReleaseType.short, ReleaseType.single})


@dataclass(slots=True)
class Resolution:
    """Clusters per kind, what is left to ask the user, and how the decisions fared."""

    artists: Clusters
    labels: Clusters
    groups: Clusters
    releases: Clusters
    works: Mapping[SourceKey, Work]
    pending: dict[CatalogKind, list[Edge]] = field(default_factory=dict)
    decision_conflicts: int = 0
    decisions_unmatched: int = 0

    def clusters(self, kind: CatalogKind) -> Clusters:
        return {
            CatalogKind.artist: self.artists,
            CatalogKind.label: self.labels,
            CatalogKind.group: self.groups,
            CatalogKind.release: self.releases,
        }[kind]


def resolve(snapshot: SourceSnapshot, decisions: Iterable[MatchDecision] = ()) -> Resolution:
    """Decide which source records belong together."""
    return _Resolver(snapshot).run(decisions)


def build_works(snapshot: SourceSnapshot) -> dict[SourceKey, Work]:
    """Reduce editions to works. Only Discogs has several editions of one work."""
    by_work: defaultdict[SourceKey, list[SourceEdition]] = defaultdict(list)
    for edition in snapshot.editions.values():
        by_work[edition.work].append(edition)
    return {key: _work(snapshot, key, editions) for key, editions in by_work.items()}


def work_title(snapshot: SourceSnapshot, key: SourceKey, editions: Sequence[SourceEdition]) -> str:
    """Return the master's title, or its first edition's when the master is only a reference."""
    master = snapshot.masters.get(key)
    if master and master.title.strip():
        return master.title
    return min(editions, key=lambda e: (e.year is None, e.year or 0, e.key)).title


def _work(snapshot: SourceSnapshot, key: SourceKey, editions: Sequence[SourceEdition]) -> Work:
    master = snapshot.masters.get(key)
    years = {e.year for e in editions if e.year}
    if master and master.year:
        years.add(master.year)
    artists = sorted(
        {c.artist for e in editions for c in e.credits if c.artist and c.artist in snapshot.artists}
    )
    known = [e.type for e in editions if e.type is not ReleaseType.unknown]
    title = work_title(snapshot, key, editions)
    return Work(
        key=key,
        title=parse_title(title),
        # The most common type among the editions; the name breaks a tie.
        type=max(sorted(set(known)), key=known.count) if known else ReleaseType.unknown,
        artists=tuple(artists),
        names=frozenset().union(*(snapshot.artists[a].names for a in artists)),
        first_year=min(years, default=None),
        years=frozenset(years),
        parallel=parallel_titles(title) if key.source is CatalogSource.discogs else (),
    )


def _pair(a: SourceKey, b: SourceKey, method: MatchMethod) -> Edge:
    return Edge(a, b, method) if a < b else Edge(b, a, method)


def _comparable(a: SourceKey, b: SourceKey) -> bool:
    """Whether two entities may be linked at all: ids of one provider are distinct on purpose.

    Bandcamp credits are text, so one artist has a key per seller and these may be joined.
    """
    return a.source is not b.source or a.source is CatalogSource.bandcamp


class _Resolver:
    def __init__(self, snapshot: SourceSnapshot) -> None:
        self._snapshot = snapshot
        self._works = build_works(snapshot)
        one_per_provider = (CatalogSource.spotify, CatalogSource.discogs)
        self._artists = Clusters(one_per_provider)
        self._labels = Clusters(one_per_provider)
        # Discogs says which of its releases are one work; Spotify has duplicates of one album.
        self._groups = Clusters((CatalogSource.discogs,))
        self._editions = Clusters(CatalogSource)
        self._hints: dict[CatalogKind, set[Edge]] = {kind: set() for kind in CatalogKind}
        self._result = Resolution(
            artists=self._artists,
            labels=self._labels,
            groups=self._groups,
            releases=self._editions,
            works=self._works,
        )

    def run(self, decisions: Iterable[MatchDecision]) -> Resolution:
        self._apply_decisions(decisions)
        buckets = self._barcode_buckets()
        self._groups_by_barcode(buckets)

        title_edges = self._artists_by_titles()
        while True:
            joined = self._artists.merge(self._artists_by_groups())
            joined += self._artists.merge(title_edges)
            group_edges, group_hints = self._groups_by_title()
            joined += self._groups.merge(group_edges)
            if not joined:
                break
        self._hints[CatalogKind.group] |= group_hints
        self._suggest_by_parallel_titles()

        self._labels_by_groups()
        self._editions_by_barcode(buckets)
        for kind in CatalogKind:
            self._result.pending[kind] = self._pending(kind)
        return self._result

    # -- decisions ---------------------------------------------------------------------------

    def _apply_decisions(self, decisions: Iterable[MatchDecision]) -> None:
        known: dict[CatalogKind, Mapping[SourceKey, object]] = {
            CatalogKind.artist: self._snapshot.artists,
            CatalogKind.label: self._snapshot.labels,
            CatalogKind.group: self._works,
            CatalogKind.release: self._snapshot.editions,
        }
        usable: list[MatchDecision] = []
        for decision in decisions:
            entities = known[decision.kind]
            if decision.left in entities and decision.right in entities:
                usable.append(decision)
            else:
                self._result.decisions_unmatched += 1
        usable.sort(key=lambda d: (d.kind, d.left, d.right))
        for decision in usable:
            if decision.decision is Decision.reject:
                self._result.clusters(decision.kind).reject(decision.left, decision.right)
        for decision in usable:
            if decision.decision is Decision.confirm and not self._confirm(decision):
                self._result.decision_conflicts += 1

    def _confirm(self, decision: MatchDecision) -> bool:
        """Join a confirmed pair. One edition means one group, so a release confirms both."""
        if decision.kind is CatalogKind.release:
            editions = self._snapshot.editions
            works = editions[decision.left].work, editions[decision.right].work
            if works[0] != works[1] and not self._groups.confirm(*works):
                return False
        return self._result.clusters(decision.kind).confirm(decision.left, decision.right)

    # -- barcodes ----------------------------------------------------------------------------

    def _barcode_buckets(self) -> list[list[SourceEdition]]:
        buckets: defaultdict[str, list[SourceEdition]] = defaultdict(list)
        for edition in self._snapshot.editions.values():
            for code in set(edition.barcodes):
                buckets[code].append(edition)
        return [
            sorted(bucket, key=lambda e: e.key)
            for bucket in buckets.values()
            if 1 < len(bucket) <= MAX_BARCODE_BUCKET
        ]

    def _groups_by_barcode(self, buckets: Iterable[Sequence[SourceEdition]]) -> None:
        """Join works that share a code, if the code points at one Discogs work at most.

        With several (a box set and an album in it) the code does not say which, so every
        pair is left pending. The titles must agree too, in case the code was mistyped.
        """
        among_others: set[Edge] = set()
        to_discogs: set[Edge] = set()
        hints = self._hints[CatalogKind.group]
        for bucket in buckets:
            works = sorted({edition.work for edition in bucket})
            anchors = [w for w in works if w.source is CatalogSource.discogs]
            others = [w for w in works if w.source is not CatalogSource.discogs]
            for a, b in combinations(others, 2):
                if self._titles_agree(a, b):
                    among_others.add(_pair(a, b, MatchMethod.barcode))
                elif a.source is not b.source:
                    hints.add(_pair(a, b, MatchMethod.barcode))
            for anchor in anchors:
                for other in others:
                    sure = len(anchors) == 1 and self._titles_agree(anchor, other)
                    (to_discogs if sure else hints).add(_pair(anchor, other, MatchMethod.barcode))
        self._groups.merge(among_others)
        self._groups.merge(to_discogs)
        hints |= to_discogs

    def _titles_agree(self, a: SourceKey, b: SourceKey) -> bool:
        return titles_agree_loosely(self._works[a].title, self._works[b].title)

    def _editions_by_barcode(self, buckets: Iterable[Sequence[SourceEdition]]) -> None:
        """Join editions of one group by code; a code on several represses joins none of them."""
        edges = {
            _pair(a.key, b.key, MatchMethod.barcode)
            for bucket in buckets
            for a, b in combinations(bucket, 2)
            if a.key.source is not b.key.source and self._groups.same(a.work, b.work)
        }
        self._editions.merge(edges)
        self._hints[CatalogKind.release] |= edges

    # -- artists -----------------------------------------------------------------------------

    def _proof(self, works: Iterable[SourceKey]) -> MatchMethod:
        """Say how strong meeting on this group is: by barcode throughout, or less directly."""
        reasons = [self._groups.reason(work) for work in works]
        if all(reason and reason.method is MatchMethod.barcode for reason in reasons):
            return MatchMethod.barcode
        return MatchMethod.shared_release

    def _artists_by_groups(self) -> set[Edge]:
        edges: set[Edge] = set()
        artists = self._snapshot.artists
        for works in self._groups.joined():
            credited = sorted({a for work in works for a in self._works[work].artists})
            method = self._proof(works)
            for a, b in combinations(credited, 2):
                if not _comparable(a, b):
                    continue
                if names_compatible(artists[a], artists[b]):
                    edges.add(_pair(a, b, method))
                elif all(sum(c.source is s for c in credited) == 1 for s in (a.source, b.source)):
                    # One sole artist on each side under different names: an alias, or another
                    # script. Worth asking.
                    self._hints[CatalogKind.artist].add(_pair(a, b, MatchMethod.shared_release))
        self._hints[CatalogKind.artist] |= edges
        return edges

    def _artists_by_titles(self) -> set[Edge]:
        """Compare artists of one name by their titles. Depends on the sources only."""
        by_name: defaultdict[str, list[SourceKey]] = defaultdict(list)
        for artist in self._snapshot.artists.values():
            for name in artist.names:
                by_name[name].append(artist.key)
        blocks = [
            sorted(block)
            for _, block in sorted(by_name.items())
            if len(block) > 1
            and (len({a.source for a in block}) > 1 or block[0].source is CatalogSource.bandcamp)
        ]
        wanted = {artist for block in blocks for artist in block}
        works_of: defaultdict[SourceKey, list[Work]] = defaultdict(list)
        for work in self._works.values():
            for credited in wanted.intersection(work.artists):
                works_of[credited].append(work)

        edges: set[Edge] = set()
        hints = self._hints[CatalogKind.artist]
        for block in blocks:
            active = [artist for artist in block if artist in works_of]
            shared = _shared_titles({artist: works_of[artist] for artist in active})
            for (a, b), titles in shared.items():
                enough = len(titles) >= MIN_SHARED_TITLES
                (edges if enough else hints).add(_pair(a, b, MatchMethod.shared_titles))
            hints.update(
                _name_pairs(active, lambda a: normalize_artist(self._snapshot.artists[a].name))
            )
        hints |= edges
        return edges

    # -- groups by artist and title ------------------------------------------------------------

    def _groups_by_title(self) -> tuple[set[Edge], set[Edge]]:
        blocks: defaultdict[tuple[SourceKey, str, str], list[Work]] = defaultdict(list)
        for work in self._works.values():
            if work.title.key:
                for root in {self._artists.find(artist) for artist in work.artists}:
                    blocks[root, work.title.key, work.title.variant].append(work)
        edges: set[Edge] = set()
        hints: set[Edge] = set()
        for block in blocks.values():
            if 1 < len(block) <= MAX_TITLE_BUCKET:
                works = sorted(block, key=lambda w: w.key)
                left = self._attach_to_discogs(works, edges, hints)
                self._join_duplicates(left, edges)
                self._suggest_between_others(left, hints)
        return edges, hints | edges

    def _attach_to_discogs(
        self, block: Sequence[Work], edges: set[Edge], hints: set[Edge]
    ) -> list[Work]:
        """Attach works to the one Discogs work that fits; return the works still without one."""
        anchors = [w for w in block if w.key.source is CatalogSource.discogs]
        others = [w for w in block if w.key.source is not CatalogSource.discogs]
        chosen: defaultdict[SourceKey, list[Work]] = defaultdict(list)
        by_key = {anchor.key: anchor for anchor in anchors}
        left: list[Work] = []
        for work in others:
            if self._groups.has(work.key, CatalogSource.discogs):
                left.append(work)
                continue
            open_to = [a for a in anchors if self._groups.can_join(work.key, a.key)]
            anchor = self._best_anchor(work, open_to)
            if anchor is not None:
                chosen[anchor.key].append(work)
                continue
            left.append(work)
            hints.update(
                _pair(work.key, a.key, MatchMethod.artist_title_year)
                for a in open_to
                if types_agree(work.type, a.type) is not Verdict.no
            )
        for key, works in chosen.items():
            for attached in _same_type_per_source(works, by_key[key].type):
                if self._rivals_attached(attached, key):
                    continue
                edges.add(_pair(key, attached.key, MatchMethod.artist_title_year))
            hints.update(_pair(key, w.key, MatchMethod.artist_title_year) for w in works)
        return left

    def _rivals_attached(self, work: Work, anchor: SourceKey) -> bool:
        """Whether an earlier round gave the Discogs work to another type from this source."""
        return any(
            member.source is work.key.source and self._works[member].type is not work.type
            for member in self._groups.members(anchor)
        )

    def _best_anchor(self, work: Work, anchors: Sequence[Work]) -> Work | None:
        """Pick the only convincing Discogs work, or none.

        The closest year decides first, then an equal type, then a master over a release that
        Discogs never grouped. Whatever is still a tie is a question for the user.
        """
        plausible = [a for a in anchors if types_agree(work.type, a.type) is not Verdict.no]
        fits = {a.key: years_agree(work, a) for a in plausible}
        sure = [
            a
            for a in plausible
            if fits[a.key] >= YearFit.reissue
            and types_agree(work.type, a.type) is Verdict.yes
            and self._credits_agree(work, a)
            and identifies_work(work.title)
        ]
        if not sure:
            return None
        best = max(fits[a.key] for a in sure)
        if best is YearFit.reissue and len(plausible) > 1:
            return None
        sure = [a for a in sure if fits[a.key] is best]
        if len({a.type for a in sure}) > 1:
            sure = [a for a in sure if a.type is work.type]
        if len(sure) > 1:
            sure = [a for a in sure if a.key.key.startswith("master:")]
        return sure[0] if len(sure) == 1 else None

    def _credits_agree(self, a: Work, b: Work) -> bool:
        """Whether one side's main artists cover the other's. The block ensures one in common.

        "A & B" may be credited to A alone elsewhere, but "A & B" is not "A & C".
        """
        return not (self._uncovered(a, b) and self._uncovered(b, a))

    def _uncovered(self, a: Work, b: Work) -> bool:
        roots = {self._artists.find(artist) for artist in b.artists}
        return any(
            self._artists.find(artist) not in roots
            and self._snapshot.artists[artist].names.isdisjoint(b.names)
            for artist in a.artists
        )

    def _join_duplicates(self, block: Sequence[Work], edges: set[Edge]) -> None:
        """Join clean and explicit, regional and Bandcamp copies of one work to each other."""
        by_type: defaultdict[str, list[Work]] = defaultdict(list)
        for work in block:
            if work.first_year and work.type is not ReleaseType.unknown:
                by_type["short" if work.type in _SHORT_TYPES else work.type].append(work)
        for works in by_type.values():
            if len(works) > 1 and identifies_work(works[0].title):
                for window in _year_windows(works):
                    edges.update(self._star(window))

    def _star(self, window: Sequence[Work]) -> Iterator[Edge]:
        # Works already tied to different Discogs works are different: leave these out, so the
        # remaining ones are not refused along with them.
        tied = {
            self._groups.find(w.key)
            for w in window
            if self._groups.has(w.key, CatalogSource.discogs)
        }
        usable = [w for w in window if len(tied) == 1 or self._groups.find(w.key) not in tied]
        for other in usable[1:]:
            if self._credits_agree(usable[0], other):
                yield _pair(usable[0].key, other.key, MatchMethod.artist_title_year)

    def _suggest_between_others(self, block: Sequence[Work], hints: set[Edge]) -> None:
        for a, b in combinations(block, 2):
            if (
                a.key.source is not b.key.source
                and types_agree(a.type, b.type) is not Verdict.no
                and not self._groups.has(a.key, b.key.source)
                and not self._groups.has(b.key, a.key.source)
            ):
                hints.add(_pair(a.key, b.key, MatchMethod.artist_title_year))

    def _suggest_by_parallel_titles(self) -> None:
        """Ask about a title that equals one part of a Discogs "Original = Translation".

        One part may be generic ("Live"), so this never joins anything.
        """
        parts: defaultdict[tuple[SourceKey, str, str], set[SourceKey]] = defaultdict(set)
        for work in self._works.values():
            for part in work.parallel:
                for artist in work.artists:
                    parts[self._artists.find(artist), part.key, part.variant].add(work.key)
        if not parts:
            return
        for work in self._works.values():
            if work.key.source is CatalogSource.discogs:
                continue
            for artist in work.artists:
                root = self._artists.find(artist)
                found = parts.get((root, work.title.key, work.title.variant), ())
                if len(found) > MAX_TITLE_BUCKET:
                    continue
                self._hints[CatalogKind.group].update(
                    _pair(work.key, key, MatchMethod.artist_title_year)
                    for key in found
                    if types_agree(work.type, self._works[key].type) is not Verdict.no
                    and self._credits_agree(work, self._works[key])
                )

    # -- labels --------------------------------------------------------------------------------

    def _labels_by_groups(self) -> None:
        labels = self._snapshot.labels
        joined = self._groups.joined()
        involved = {work for works in joined for work in works}
        used: defaultdict[SourceKey, set[SourceKey]] = defaultdict(set)
        for edition in self._snapshot.editions.values():
            if edition.work in involved:
                used[edition.work].update(c.label for c in edition.labels if c.label in labels)

        edges: set[Edge] = set()
        for works in joined:
            by_name: defaultdict[str, set[SourceKey]] = defaultdict(set)
            for label in {label for work in works for label in used[work]}:
                by_name[labels[label].name_key].add(label)
            method = self._proof(works)
            for name, found in by_name.items():
                if name:
                    edges.update(
                        _pair(a, b, method)
                        for a, b in combinations(sorted(found), 2)
                        if _comparable(a, b)
                    )
        self._labels.merge(edges)

        hints = self._hints[CatalogKind.label]
        hints |= edges
        blocks: defaultdict[str, list[SourceKey]] = defaultdict(list)
        for label_entity in labels.values():
            if label_entity.name_key:
                blocks[label_entity.name_key].append(label_entity.key)
        for block in blocks.values():
            hints.update(_name_pairs(sorted(block), lambda label: labels[label].name_key))

    # -- pending -------------------------------------------------------------------------------

    def _pending(self, kind: CatalogKind) -> list[Edge]:
        """Return what was considered but not joined: the best pair per pair of entities."""
        clusters = self._result.clusters(kind)
        best: dict[tuple[SourceKey, SourceKey], Edge] = {}
        for edge in sorted(self._hints[kind], key=lambda e: (-CONFIDENCE[e.method], e)):
            if clusters.can_join(edge.a, edge.b):
                roots = sorted((clusters.find(edge.a), clusters.find(edge.b)))
                best.setdefault((roots[0], roots[1]), edge)
        return sorted(best.values())


def _shared_titles(
    works_of: Mapping[SourceKey, Sequence[Work]],
) -> dict[tuple[SourceKey, SourceKey], set[str]]:
    """Count distinctive titles each pair of artists shares in compatible years."""
    by_title: defaultdict[tuple[str, str], list[tuple[SourceKey, Work]]] = defaultdict(list)
    for artist, works in sorted(works_of.items()):
        for work in works:
            if work.first_year and is_distinctive(work):
                by_title[work.title.key, work.title.variant].append((artist, work))
    shared: defaultdict[tuple[SourceKey, SourceKey], set[str]] = defaultdict(set)
    for (title, _), entries in by_title.items():
        if len(entries) > MAX_TITLE_BUCKET:
            continue
        for (a, work_a), (b, work_b) in combinations(entries, 2):
            if (
                a != b
                and _comparable(a, b)
                and work_a.key != work_b.key
                and title not in shared.get((a, b), ())
                and types_agree(work_a.type, work_b.type) is not Verdict.no
                and years_agree(work_a, work_b) >= YearFit.edition
            ):
                shared[a, b].add(title)
    return shared


def _name_pairs(block: Sequence[SourceKey], name: Callable[[SourceKey], str]) -> Iterator[Edge]:
    """Pair entities of different sources that have nothing in common but the name."""
    by_source: defaultdict[CatalogSource, list[SourceKey]] = defaultdict(list)
    for key in block:
        by_source[key.source].append(key)
    ranked = sorted(by_source, key=SOURCE_PRIORITY.__getitem__)
    for first, second in combinations(ranked, 2):
        for entity in by_source[second]:
            same = (other for other in by_source[first] if name(other) == name(entity))
            for _, other in zip(range(MAX_NAME_SUGGESTIONS), same, strict=False):
                yield _pair(entity, other, MatchMethod.name)


def _same_type_per_source(works: Sequence[Work], anchor_type: ReleaseType) -> Iterator[Work]:
    """Drop works that compete for one Discogs work, such as a single and an EP of one name."""
    by_source: defaultdict[CatalogSource, list[Work]] = defaultdict(list)
    for work in works:
        by_source[work.key.source].append(work)
    for rivals in by_source.values():
        if len({work.type for work in rivals}) == 1:
            yield from rivals
        else:
            yield from (work for work in rivals if work.type is anchor_type)


def _year_windows(works: Sequence[Work]) -> list[list[Work]]:
    """Split works of one artist, title and type into runs that are one work.

    A run starts at its earliest year and spans the tolerance, so 2000, 2001 and 2002 do not
    chain together. A title that announces a re-edition joins the only run there is, however
    much later it came out, unless the title is the artist's own name.
    """
    plain = sorted(
        (w for w in works if not w.title.is_reissue), key=lambda w: (w.first_year or 0, w.key)
    )
    marked = sorted(
        (w for w in works if w.title.is_reissue), key=lambda w: (w.first_year or 0, w.key)
    )
    windows = _runs(plain)
    originals = len(windows)
    rest: list[Work] = []
    for work in marked:
        year = work.first_year or 0
        near = [w for w in windows if abs(year - (w[0].first_year or 0)) <= YEAR_TOLERANCE]
        if not near and originals == 1 and not is_self_titled(work):
            near = [w for w in windows if year >= (w[0].first_year or 0)]
        if len(near) == 1:
            near[0].append(work)
        else:
            rest.append(work)
    return [*windows, *_runs(rest)]


def _runs(works: Sequence[Work]) -> list[list[Work]]:
    runs: list[list[Work]] = []
    for work in works:
        if runs and (work.first_year or 0) - (runs[-1][0].first_year or 0) <= YEAR_TOLERANCE:
            runs[-1].append(work)
        else:
            runs.append([work])
    return runs
