"""Turning album ids into stored albums, whatever produced the ids.

An artist walk and a label search disagree only about where the identifiers come from.
Everything after that — fetching albums in batches, taking their track lists, optionally
paying for the per-track read that supplies ISRC — is the same work, so it lives here and
both use cases call it. Persistence stays with them, because what an album is linked to
differs: an artist walk records ``artist_albums`` edges, a label search has none.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

import structlog

from uyecat.app.stop import (
    MAX_CONSECUTIVE_FAILURES,
)
from uyecat.domain.errors import (
    NotAuthorizedError,
    QuotaExhaustedError,
    ScraperError,
)
from uyecat.domain.models import (
    Album,
    ArtistCredit,
    RawPayload,
    Track,
)
from uyecat.domain.ports import (
    CatalogGateway,
)

log = structlog.get_logger(__name__)

DEFAULT_ALBUM_BATCH = 20


@dataclass(frozen=True, slots=True)
class AlbumBatch:
    """One batch of albums, with everything reached through them."""

    albums: list[Album] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    raw: list[RawPayload] = field(default_factory=list)
    counters: Counter[str] = field(default_factory=Counter)

    @property
    def credits(self) -> list[ArtistCredit]:
        """Collaborators seen on these releases and tracks, stored as placeholders."""
        seen: dict[str, ArtistCredit] = {}
        for album in self.albums:
            seen.update({credit.source_id.value: credit for credit in album.artists})
        for track in self.tracks:
            seen.update({credit.source_id.value: credit for credit in track.artists})
        return list(seen.values())

    def add(self, other: AlbumBatch) -> None:
        self.albums.extend(other.albums)
        self.tracks.extend(other.tracks)
        self.raw.extend(other.raw)
        self.counters.update(other.counters)


@dataclass(slots=True)
class FailureStreak:
    """How many albums in a row could not be read.

    Its owner decides how far a row reaches. An artist walk shares one between all the artists
    of a run: with few albums each, none of them alone would show that the source is down.
    """

    length: int = 0


def incomplete(counters: Mapping[str, int]) -> bool:
    """Whether a walk that reached its end lacks something it was meant to store."""
    return any(counters.get(key) for key in ("albums_missing", "albums_failed", "tracks_missing"))


class AlbumFetcher:
    """Reads albums and their tracks from the catalog, in batches the API accepts."""

    def __init__(
        self,
        gateway: CatalogGateway,
        *,
        fetch_tracks: bool = True,
        fetch_full_tracks: bool = True,
        streak: FailureStreak | None = None,
    ) -> None:
        self._gateway = gateway
        self._fetch_tracks = fetch_tracks
        self._fetch_full_tracks = fetch_full_tracks
        self._streak = streak or FailureStreak()

    async def fetch(self, album_ids: Sequence[str]) -> AlbumBatch:
        """Read the albums whole: one that cannot be, with its tracks, is only counted.

        A failed batch does not say which album is at fault, so its albums are read again one
        by one. ``MAX_CONSECUTIVE_FAILURES`` in a row is not about the albums any more, and
        the last error is raised.
        """
        try:
            batch = await self._read(album_ids)
        except QuotaExhaustedError, NotAuthorizedError:
            raise
        except ScraperError as exc:
            if len(album_ids) == 1:
                return self._step_over(album_ids[0], exc)
            log.warning(
                "album batch failed, reading one by one", size=len(album_ids), error=str(exc)
            )
            batch = AlbumBatch()
            for album_id in album_ids:
                batch.add(await self.fetch([album_id]))
            return batch
        self._streak.length = 0
        return batch

    def _step_over(self, album_id: str, exc: ScraperError) -> AlbumBatch:
        self._streak.length += 1
        if self._streak.length >= MAX_CONSECUTIVE_FAILURES:
            raise exc
        log.warning("could not read album", album_id=album_id, error=str(exc))
        return AlbumBatch(counters=Counter(albums_failed=1))

    async def _read(self, album_ids: Sequence[str]) -> AlbumBatch:
        counters: Counter[str] = Counter()
        fetched = await self._gateway.get_albums(list(album_ids))
        albums = [item.value for item in fetched]
        batch = AlbumBatch(albums=albums, raw=[item.raw for item in fetched], counters=counters)
        counters["albums"] += len(albums)
        counters["albums_missing"] += len(album_ids) - len(albums)

        if self._fetch_tracks:
            for album in albums:
                tracks, raw = await self._simplified_tracks(album)
                batch.tracks.extend(tracks)
                batch.raw.extend(raw)
                if (short := (album.tracks_total or 0) - len(tracks)) > 0:
                    counters["tracks_missing"] += short
        if self._fetch_full_tracks and batch.tracks:
            await self._complete_tracks(batch)
        counters["tracks"] += len(batch.tracks)
        return batch

    async def _complete_tracks(self, batch: AlbumBatch) -> None:
        """Replace the simplified tracks of the whole batch with full ones.

        Asked for together, because the endpoint takes 50 ids and few albums have that many.
        A track the provider does not return is counted and keeps its simplified form.
        """
        ids = dict.fromkeys(track.source_id.value for track in batch.tracks)
        full = {
            item.value.source_id.value: item for item in await self._gateway.get_tracks(list(ids))
        }
        batch.raw.extend(item.raw for item in full.values())
        found = [full.get(track.source_id.value) for track in batch.tracks]
        batch.counters["tracks_missing"] += found.count(None)
        # Keep the album we walked: a compilation track resolves to the same release.
        batch.tracks[:] = [
            replace(item.value, album_source_id=track.album_source_id) if item else track
            for item, track in zip(found, batch.tracks, strict=True)
        ]

    async def _simplified_tracks(self, album: Album) -> tuple[list[Track], list[RawPayload]]:
        """Take the album's own track page when it holds all of them.

        A full album payload carries its first page inline, and that page is the same
        ``SimplifiedTrack`` objects ``/albums/{id}/tracks`` would serve — so asking for
        them again buys nothing. The provider states the length, so the decision is its
        own: a simplified album reports no total and is paged as before.

        These tracks get no ``raw_payloads`` row of their own; the album's stored response
        already contains them, which is what ``backfill`` reads them back out of.
        """
        if album.tracks_total is not None and len(album.tracks) >= album.tracks_total:
            return list(album.tracks), []
        paged = [item async for item in self._gateway.iter_album_tracks(album.source_id.value)]
        return [item.value for item in paged], [item.raw for item in paged]
