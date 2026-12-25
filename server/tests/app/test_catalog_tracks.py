"""Numbering the recordings of an artist, and settling the ids that several of them claim."""

import random
from collections import Counter

import pytest

from uyemanager.app.catalog_content import (
    assign_ids,
)
from uyemanager.app.catalog_tracks import (
    place,
    settle,
)
from uyemanager.domain.catalog import (
    CatalogSource,
    MatchMethod,
    SourceKey,
    TrackClaim,
)
from uyemanager.domain.track_matching import (
    TrackRecord,
)

S, B = CatalogSource.spotify, CatalogSource.bandcamp


def test_recordings_are_numbered_without_gaps_from_the_number_given() -> None:
    def track(key: str, title: str, isrc: str | None = None) -> TrackRecord:
        return TrackRecord.of(SourceKey(S, key), title, "Burial", duration_ms=238_000, isrc=isrc)

    code = "GBAYE0700001"
    placed = place([track("a", "Raver"), track("b", "Archangel", code), track("c", "Raver")], 7)

    assert [(p.cluster, p.key.key, p.method, p.isrc) for p in placed] == [
        (7, "a", MatchMethod.artist_title_duration, None),
        (7, "c", MatchMethod.artist_title_duration, None),
        (8, "b", None, code),
    ]


@pytest.mark.parametrize("seed", range(30))
def test_settling_only_what_is_contested_equals_assigning_every_id(seed: int) -> None:
    """The store keeps ids claimed one to one, and hands over all others."""
    chance = random.Random(seed)  # noqa: S311
    keys = [SourceKey(chance.choice((S, B)), str(n)) for n in range(60)]
    previous = {key: chance.randrange(1, 25) for key in keys if chance.random() < 0.8}
    recordings: dict[int, list[SourceKey]] = {}
    for key in keys:
        recordings.setdefault(chance.randrange(30), []).append(key)

    pairs = {
        (n, previous[k]) for n, members in recordings.items() for k in members if k in previous
    }
    per_recording = Counter(n for n, _ in pairs)
    per_id = Counter(track_id for _, track_id in pairs)
    contested = {n for n, i in pairs if per_recording[n] > 1 or per_id[i] > 1}
    kept = {n: i for n, i in pairs if n not in contested}
    kept |= settle(TrackClaim(n, k, previous.get(k)) for n in contested for k in recordings[n])

    def rank(key: SourceKey) -> tuple[bool, str]:
        return key.source is not S, key.key

    ordered = sorted(recordings, key=lambda n: min(map(rank, recordings[n])))
    everything = assign_ids([recordings[n] for n in ordered], previous)
    assert kept == {n: i for n, i in zip(ordered, everything, strict=True) if i is not None}
    assert contested
