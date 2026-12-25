"""Turning clusters of source records into catalog rows. Pure.

**Ids.** A catalog id follows its members, see ``assign_ids``.

**Which source a field comes from.** Labels and catalogue numbers: Discogs, then Spotify, then
Bandcamp. Group titles, types and edition titles: the same order, skipping an unknown type.
Artist names: Spotify first, since a Discogs name may carry a number. The year of a group is
the earliest known anywhere. Columns only one source has (formats, country, popularity, cover,
buy URL, tags) are read by the store from the edition named in ``CatalogRelease.origins``.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from uyecat.domain.normalization import (
    is_various,
    normalize_name,
)
from uyemanager.domain.catalog import (
    CONFIDENCE,
    PENDING_CONFIDENCE,
    SOURCE_PRIORITY,
    CatalogContent,
    CatalogEntity,
    CatalogGroup,
    CatalogGroupArtist,
    CatalogKind,
    CatalogLink,
    CatalogRelease,
    CatalogReleaseLabel,
    CatalogSource,
    Credit,
    CreditRole,
    LinkStatus,
    MatchMethod,
    ReleaseType,
    SourceEdition,
    SourceKey,
    SourceMention,
    SourceSnapshot,
)
from uyemanager.domain.clustering import (
    Clusters,
)
from uyemanager.domain.resolution import (
    Resolution,
    work_title,
)

_ARTIST_NAME_ORDER = (CatalogSource.spotify, CatalogSource.discogs, CatalogSource.bandcamp)


def _rank(key: SourceKey) -> tuple[int, str]:
    return SOURCE_PRIORITY[key.source], key.key


def group_members(keys: Iterable[SourceKey], clusters: Clusters) -> list[list[SourceKey]]:
    """List clusters, singletons included. Members by source priority, clusters by first key."""
    found: defaultdict[SourceKey, list[SourceKey]] = defaultdict(list)
    for key in keys:
        found[clusters.find(key)].append(key)
    return sorted((sorted(members, key=_rank) for members in found.values()), key=lambda m: m[0])


def assign_ids(
    clusters: Sequence[Sequence[SourceKey]], previous: Mapping[SourceKey, int]
) -> list[int | None]:
    """Decide which cluster keeps which existing id; ``None`` means it needs a new one.

    An id goes to the cluster holding most of its former members, and a cluster takes one id:

    - unchanged members keep their id, and so does a cluster that only gained new members;
    - on a merge the id with most members in the result survives, then the lowest; the others
      are retired and never reused;
    - on a split the larger part keeps the id, then the part that sorts first; other parts
      get new ids.
    """
    claims = [
        (-count, catalog_id, index)
        for index, members in enumerate(clusters)
        for catalog_id, count in Counter(
            previous[member] for member in members if member in previous
        ).items()
    ]
    assigned: list[int | None] = [None] * len(clusters)
    taken: set[int] = set()
    for _, catalog_id, index in sorted(claims):
        if assigned[index] is None and catalog_id not in taken:
            assigned[index] = catalog_id
            taken.add(catalog_id)
    return assigned


@dataclass(frozen=True, slots=True)
class Numbered:
    """The clusters of one kind with their ids, and the way back from a source key."""

    clusters: Sequence[Sequence[SourceKey]]
    ids: Sequence[int]
    by_key: Mapping[SourceKey, int]

    @classmethod
    def of(cls, clusters: Sequence[Sequence[SourceKey]], ids: Sequence[int]) -> Numbered:
        by_key = {
            key: catalog_id
            for members, catalog_id in zip(clusters, ids, strict=True)
            for key in members
        }
        return cls(clusters, ids, by_key)

    def items(self) -> Iterable[tuple[int, Sequence[SourceKey]]]:
        return zip(self.ids, self.clusters, strict=True)


def build_content(
    snapshot: SourceSnapshot, resolution: Resolution, numbered: Mapping[CatalogKind, Numbered]
) -> CatalogContent:
    """Make every row of the catalog that does not need another look at the sources."""
    editions_of: defaultdict[SourceKey, list[SourceEdition]] = defaultdict(list)
    for edition in snapshot.editions.values():
        editions_of[edition.work].append(edition)
    for editions in editions_of.values():
        editions.sort(key=lambda e: e.key)

    artist_ids = numbered[CatalogKind.artist].by_key
    groups: list[CatalogGroup] = []
    group_artists: list[CatalogGroupArtist] = []
    for group_id, works in numbered[CatalogKind.group].items():
        groups.append(_group(group_id, works, snapshot, resolution, editions_of))
        credited = [e for work in works for e in editions_of[work]]
        group_artists.extend(_group_artists(group_id, credited, artist_ids))

    releases: list[CatalogRelease] = []
    release_labels: list[CatalogReleaseLabel] = []
    for release_id, keys in numbered[CatalogKind.release].items():
        editions = [snapshot.editions[key] for key in keys]
        group_id = numbered[CatalogKind.group].by_key[editions[0].work]
        releases.append(_release(release_id, group_id, editions))
        release_labels.extend(
            _release_labels(release_id, editions, numbered[CatalogKind.label].by_key)
        )

    return CatalogContent(
        artists=tuple(
            CatalogEntity(artist_id, _artist_name(members, snapshot))
            for artist_id, members in numbered[CatalogKind.artist].items()
        ),
        labels=tuple(
            CatalogEntity(label_id, snapshot.labels[members[0]].name)
            for label_id, members in numbered[CatalogKind.label].items()
        ),
        groups=tuple(groups),
        releases=tuple(releases),
        group_artists=tuple(group_artists),
        release_labels=tuple(release_labels),
        links={kind: tuple(_links(kind, resolution, numbered[kind])) for kind in CatalogKind},
        mentions=tuple(_mentions(snapshot)),
    )


def _mentions(snapshot: SourceSnapshot) -> Iterable[SourceMention]:
    """List where the names occur that have no id at their source: they were seen there first."""
    for key, edition in snapshot.editions.items():
        if key.source is CatalogSource.discogs:
            continue
        for label in edition.labels:
            yield SourceMention(CatalogKind.label, label.label, key)
        if key.source is CatalogSource.bandcamp:
            for credit in (*edition.credits, *edition.appearances):
                if credit.artist:
                    yield SourceMention(CatalogKind.artist, credit.artist, key)


def _artist_name(members: Sequence[SourceKey], snapshot: SourceSnapshot) -> str:
    first = min(members, key=lambda key: _ARTIST_NAME_ORDER.index(key.source))
    return snapshot.artists[first].name


def _group(
    group_id: int,
    works: Sequence[SourceKey],
    snapshot: SourceSnapshot,
    resolution: Resolution,
    editions_of: Mapping[SourceKey, Sequence[SourceEdition]],
) -> CatalogGroup:
    described = [resolution.works[key] for key in works]
    # Among copies of one source prefer the plain title to "... (Deluxe Edition)".
    titled = min(
        described,
        key=lambda w: (SOURCE_PRIORITY[w.key.source], w.title.is_reissue, w.first_year or 0, w.key),
    )
    known = (w.type for w in described if w.type is not ReleaseType.unknown)
    release_type = next(known, ReleaseType.unknown)
    return CatalogGroup(
        id=group_id,
        title=work_title(snapshot, titled.key, editions_of[titled.key]),
        type=ReleaseType.single if release_type is ReleaseType.short else release_type,
        year=min((w.first_year for w in described if w.first_year), default=None),
    )


def _group_artists(
    group_id: int, editions: Sequence[SourceEdition], artist_ids: Mapping[SourceKey, int]
) -> Iterable[CatalogGroupArtist]:
    """List each main artist once, then Bandcamp's track artists.

    Artists not linked to each other are all listed, even under one name. Appearances known to
    the other sources are added by the store.
    """
    seen: set[int | str] = set()
    unlinked: dict[str, str] = {}
    position = 0
    for credit in (credit for edition in editions for credit in edition.credits):
        artist_id = artist_ids.get(credit.artist) if credit.artist else None
        if artist_id is None:
            unlinked.setdefault(_text_credit_key(credit), credit.name)
        elif artist_id not in seen:
            seen |= {artist_id, _text_credit_key(credit)}
            yield CatalogGroupArtist(group_id, position, artist_id, credit.name)
            position += 1
    for key, name in unlinked.items():
        if key and key not in seen:
            yield CatalogGroupArtist(group_id, position, None, name)
            position += 1
    for credit in (credit for edition in editions for credit in edition.appearances):
        artist_id = artist_ids.get(credit.artist) if credit.artist else None
        if artist_id is not None and artist_id not in seen:
            seen.add(artist_id)
            yield CatalogGroupArtist(
                group_id, position, artist_id, credit.name, CreditRole.appearance
            )
            position += 1


def _text_credit_key(credit: Credit) -> str:
    return "various artists" if is_various(credit.name) else normalize_name(credit.name)


def _release(release_id: int, group_id: int, editions: Sequence[SourceEdition]) -> CatalogRelease:
    origins: dict[CatalogSource, str] = {}
    for edition in editions:
        origins.setdefault(edition.key.source, edition.key.key)
    return CatalogRelease(
        id=release_id,
        group_id=group_id,
        title=editions[0].title,
        year=next((e.year for e in editions if e.year), None),
        barcode=next((min(e.barcodes) for e in editions if e.barcodes), None),
        origins=origins,
    )


def _release_labels(
    release_id: int, editions: Sequence[SourceEdition], label_ids: Mapping[SourceKey, int]
) -> Iterable[CatalogReleaseLabel]:
    """List labels by source priority. A weaker source adds only labels not listed yet."""
    listed: dict[tuple[int, str], CatalogSource] = {}
    owners: dict[int, CatalogSource] = {}
    for edition in editions:
        source = edition.key.source
        for credit in edition.labels:
            label_id = label_ids.get(credit.label)
            if label_id is not None and owners.setdefault(label_id, source) is source:
                listed.setdefault((label_id, credit.catno), source)
    for position, ((label_id, catno), source) in enumerate(listed.items()):
        yield CatalogReleaseLabel(release_id, position, label_id, catno, source)


def _links(kind: CatalogKind, resolution: Resolution, numbered: Numbered) -> Iterable[CatalogLink]:
    clusters = resolution.clusters(kind)
    for catalog_id, members in numbered.items():
        for index, key in enumerate(members):
            reason = clusters.reason(key)
            # The first member is the entity itself; the others were linked to it.
            if index == 0 or reason is None:
                yield CatalogLink(key, catalog_id, MatchMethod.origin, 1.0, LinkStatus.auto)
                continue
            by_user = reason.method is MatchMethod.decision
            yield CatalogLink(
                source_key=key,
                entity_id=catalog_id,
                method=reason.method,
                confidence=CONFIDENCE[reason.method],
                status=LinkStatus.confirmed if by_user else LinkStatus.auto,
                matched=reason.b if reason.a == key else reason.a,
            )
    for edge in resolution.pending[kind]:
        matched, proposed = sorted((edge.a, edge.b), key=_rank)
        yield CatalogLink(
            source_key=proposed,
            entity_id=numbered.by_key[matched],
            method=edge.method,
            confidence=min(CONFIDENCE[edge.method], PENDING_CONFIDENCE),
            status=LinkStatus.pending,
            matched=matched,
        )
