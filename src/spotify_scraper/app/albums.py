"""Turning album ids into stored albums, whatever produced the ids.

An artist walk and a label search disagree only about where the identifiers come from.
Everything after that — fetching albums in batches, taking their track lists, optionally
paying for the per-track read that supplies ISRC — is the same work, so it lives here and
both use cases call it. Persistence stays with them, because what an album is linked to
differs: an artist walk records ``artist_albums`` edges, a label search has none.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from spotify_scraper.domain.models import (
    Album,
    ArtistCredit,
    Fetched,
    RawPayload,
    Track,
)
from spotify_scraper.domain.ports import CatalogGateway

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


class AlbumFetcher:
    """Reads albums and their tracks from the catalog, in batches the API accepts."""

    def __init__(
        self,
        gateway: CatalogGateway,
        *,
        fetch_tracks: bool = True,
        fetch_full_tracks: bool = True,
    ) -> None:
        self._gateway = gateway
        self._fetch_tracks = fetch_tracks
        self._fetch_full_tracks = fetch_full_tracks

    async def fetch(self, album_ids: Sequence[str]) -> AlbumBatch:
        counters: Counter[str] = Counter()
        fetched = await self._gateway.get_albums(list(album_ids))
        albums = [item.value for item in fetched]
        batch = AlbumBatch(albums=albums, raw=[item.raw for item in fetched], counters=counters)
        counters["albums"] += len(albums)
        counters["albums_missing"] += len(album_ids) - len(albums)

        for album in albums:
            tracks, raw = await self._tracks_of(album, counters)
            batch.tracks.extend(tracks)
            batch.raw.extend(raw)
        counters["tracks"] += len(batch.tracks)
        return batch

    async def _tracks_of(
        self, album: Album, counters: Counter[str]
    ) -> tuple[list[Track], list[RawPayload]]:
        if not self._fetch_tracks:
            return [], []
        simplified, raw = await self._simplified_tracks(album)
        if not self._fetch_full_tracks or not simplified:
            return simplified, raw

        full = await self._gateway.get_tracks([track.source_id.value for track in simplified])
        counters["tracks_missing"] += len(simplified) - len(full)
        by_id: dict[str, Fetched[Track]] = {item.value.source_id.value: item for item in full}
        chosen = [by_id.get(track.source_id.value) for track in simplified]
        # Keep the album we walked: a compilation track resolves to the same release.
        return (
            [
                replace(item.value, album_source_id=album.source_id) if item else track
                for item, track in zip(chosen, simplified, strict=True)
            ],
            [item.raw for item in chosen if item],
        )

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
