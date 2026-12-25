"""Deciding which Spotify and Bandcamp tracks are the same recording. Pure.

Works on the tracks of one catalog artist at a time: the first credit of each track, mapped
through the artists already resolved. Rules, strongest first:

1. One source track is one record, however many releases list it.
2. ISRC: the code is equal, the titles agree loosely, version included, and the durations are
   close.
3. Title, within Spotify: title, version, re-edition mark, explicit flag and duration are equal.
4. Title, Bandcamp to Spotify: a distinctive title, version and re-edition mark are equal, and
   exactly one recording has a close duration.

A recording never holds two ISRCs. Copies without a code that match several coded recordings
join each other and none of those. A track without a duration joins by ISRC only, and so does one
whose artist is a placeholder.

Durations inside Spotify must be equal to the millisecond: tracks alike in everything else but up
to a second apart share an ISRC only about half of the time.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Final

from uyecat.domain.normalization import (
    is_placeholder_artist,
    normalize_artist,
)
from uyemanager.domain.catalog import (
    CatalogSource,
    MatchMethod,
    SourceKey,
)
from uyemanager.domain.clustering import (
    Clusters,
    Edge,
)
from uyemanager.domain.matching import (
    is_distinctive_title,
    titles_agree_loosely,
)
from uyemanager.domain.versions import (
    TitleKey,
    parse_title,
)

# How far apart two copies with one ISRC may be: another master, or silence at the end.
ISRC_TOLERANCE_MS: Final = 10_000
# Bandcamp states whole seconds, cut off rather than rounded.
BANDCAMP_TOLERANCE_MS: Final = 2_000

# Country, registrant, year, number.
_ISRC = re.compile(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}")


def normalize_isrc(value: str | None) -> str | None:
    """Return the 12 characters of a code, so "US-AQB-05-00264" equals "usaqb0500264".

    Spaces and hyphens are dropped. ``None`` when the rest is not an ISRC.
    """
    code = "".join(char for char in value or "" if char not in " -").upper()
    return code if _ISRC.fullmatch(code) else None


@dataclass(frozen=True, slots=True)
class TrackRecord:
    """One source track reduced to what is compared; see ``of``.

    ``artist`` is a comparison key, empty for a placeholder. ``isrc`` is normalized.
    """

    key: SourceKey
    title: TitleKey
    artist: str
    duration_ms: int | None = None
    isrc: str | None = None
    explicit: bool = False

    @classmethod
    def of(
        cls,
        key: SourceKey,
        title: str,
        artist: str,
        *,
        duration_ms: int | None = None,
        isrc: str | None = None,
        explicit: bool = False,
    ) -> TrackRecord:
        """Build a record from source values. *artist* is the name of the first credit.

        A duration of 0 is how a source leaves it out.
        """
        return cls(
            key=key,
            title=parse_title(title),
            artist="" if is_placeholder_artist(artist) else normalize_artist(artist),
            duration_ms=duration_ms if duration_ms and duration_ms > 0 else None,
            isrc=normalize_isrc(isrc),
            explicit=explicit,
        )


def match_tracks(tracks: Iterable[TrackRecord]) -> Clusters:
    """Join the tracks of one catalog artist into recordings.

    The result does not depend on the order of *tracks*. A track that is not in
    ``Clusters.joined()`` is a recording of its own.
    """
    records = sorted({track.key: track for track in tracks}.values(), key=lambda t: t.key)
    clusters = Clusters(tags={track.key: track.isrc for track in records if track.isrc})
    _join_by_isrc(clusters, records)
    titled = [t for t in records if t.artist and t.title.key and t.duration_ms is not None]
    spotify = [t for t in titled if t.key.source is CatalogSource.spotify]
    clusters.merge(_spotify_edges(spotify))
    bandcamp = [t for t in titled if t.key.source is CatalogSource.bandcamp]
    clusters.merge(_bandcamp_edges(clusters, bandcamp, spotify))
    return clusters


def _pair(a: SourceKey, b: SourceKey, method: MatchMethod) -> Edge:
    return Edge(a, b, method) if a < b else Edge(b, a, method)


def _close(a: TrackRecord, b: TrackRecord, tolerance_ms: int) -> bool:
    """Whether both durations are known and at most *tolerance_ms* apart."""
    if a.duration_ms is None or b.duration_ms is None:
        return False
    return abs(a.duration_ms - b.duration_ms) <= tolerance_ms


def _join_by_isrc(clusters: Clusters, records: Iterable[TrackRecord]) -> None:
    buckets: defaultdict[str, list[TrackRecord]] = defaultdict(list)
    for track in records:
        if track.isrc:
            buckets[track.isrc].append(track)
    shared = [bucket for bucket in buckets.values() if len(bucket) > 1]
    clusters.merge(
        _pair(a.key, b.key, MatchMethod.isrc)
        for bucket in shared
        for a, b in combinations(bucket, 2)
        if _close(a, b, ISRC_TOLERANCE_MS) and titles_agree_loosely(a.title, b.title)
    )
    clusters.merge([edge for bucket in shared for edge in _untimed_edges(clusters, bucket)])


def _untimed_edges(clusters: Clusters, bucket: Sequence[TrackRecord]) -> Iterator[Edge]:
    """Place the tracks of one ISRC that have no duration.

    Such a track must not bridge recordings whose durations tell them apart, so it joins the
    only one that fits. When no track of the code has a duration, the titles decide.
    """
    timed = [t for t in bucket if t.duration_ms is not None]
    untimed = [t for t in bucket if t.duration_ms is None]
    if not timed:
        for a, b in combinations(untimed, 2):
            if titles_agree_loosely(a.title, b.title):
                yield _pair(a.key, b.key, MatchMethod.isrc)
        return
    for track in untimed:
        fitting = {
            clusters.find(t.key) for t in timed if titles_agree_loosely(track.title, t.title)
        }
        if len(fitting) == 1:
            yield _pair(track.key, fitting.pop(), MatchMethod.isrc)


def _spotify_edges(tracks: Iterable[TrackRecord]) -> Iterator[Edge]:
    alike: defaultdict[tuple[str, str, bool, bool, int | None], list[TrackRecord]] = defaultdict(
        list
    )
    for t in tracks:
        title = t.title
        alike[title.key, title.variant, title.is_reissue, t.explicit, t.duration_ms].append(t)
    for copies in alike.values():
        codes = {t.isrc for t in copies if t.isrc}
        # With several codes nothing says which one a copy without a code belongs to.
        joined = copies if len(codes) <= 1 else [t for t in copies if not t.isrc]
        for other in joined[1:]:
            yield _pair(joined[0].key, other.key, MatchMethod.artist_title_duration)


def _bandcamp_edges(
    clusters: Clusters, bandcamp: Iterable[TrackRecord], spotify: Iterable[TrackRecord]
) -> list[Edge]:
    """Match Bandcamp tracks to the only recording that fits.

    Bandcamp tracks already joined by ISRC are placed together, and stay as they are once a
    Spotify track is among them: otherwise they could bridge two Spotify recordings.
    """
    by_title: defaultdict[tuple[str, str, bool], list[TrackRecord]] = defaultdict(list)
    for t in spotify:
        by_title[t.title.key, t.title.variant, t.title.is_reissue].append(t)
    fitting: defaultdict[SourceKey, set[SourceKey]] = defaultdict(set)
    for t in bandcamp:
        if clusters.has(t.key, CatalogSource.spotify):
            continue
        fitting[clusters.find(t.key)].update(
            clusters.find(candidate.key)
            for candidate in by_title.get((t.title.key, t.title.variant, t.title.is_reissue), ())
            if _close(t, candidate, BANDCAMP_TOLERANCE_MS)
            and is_distinctive_title(t.title, {t.artist, candidate.artist})
        )
    return [
        _pair(root, recordings.pop(), MatchMethod.artist_title_duration)
        for root, recordings in fitting.items()
        if len(recordings) == 1
    ]
