"""An in-memory Discogs gateway for use-case and CLI tests."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from spotify_scraper.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsFetched,
    DiscogsLabel,
    DiscogsMaster,
    DiscogsRawPayload,
    DiscogsRelease,
    DiscogsSearchHit,
    DiscogsTarget,
    ListedMaster,
    ListedRelease,
    ListingPage,
)


def listing(
    page: int,
    total: int,
    releases: tuple[ListedRelease, ...] = (),
    masters: tuple[ListedMaster, ...] = (),
) -> ListingPage:
    return ListingPage(page=page, total_pages=total, releases=releases, masters=masters)


def raw(kind: DiscogsEntityType, entity_id: int, path: str) -> DiscogsRawPayload:
    return DiscogsRawPayload(
        entity_type=kind,
        entity_id=entity_id,
        endpoint=path,
        payload={"id": entity_id},
        fetched_at=datetime(2026, 12, 18, tzinfo=UTC),
    )


@dataclass
class FakeDiscogsGateway:
    """Serves canned pages. Every call is one request, recorded in ``calls``.

    ``failures`` maps a call key (``release:12``, ``artist_page:1:2``) to an exception raised
    by that call while the entry stays; a test removes it to model the next run.
    """

    artists: dict[int, DiscogsArtist] = field(default_factory=dict)
    labels: dict[int, DiscogsLabel] = field(default_factory=dict)
    artist_pages: dict[int, list[ListingPage]] = field(default_factory=dict)
    label_pages: dict[int, list[ListingPage]] = field(default_factory=dict)
    versions: dict[int, list[ListingPage]] = field(default_factory=dict)
    releases: dict[int, DiscogsRelease] = field(default_factory=dict)
    masters: dict[int, DiscogsMaster] = field(default_factory=dict)
    search_hits: list[DiscogsSearchHit] = field(default_factory=list)
    failures: dict[str, Exception] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    @property
    def request_count(self) -> int:
        return len(self.calls)

    def _call(self, key: str) -> None:
        self.calls.append(key)
        if key in self.failures:
            raise self.failures[key]

    def count(self, prefix: str) -> int:
        return sum(1 for call in self.calls if call.startswith(prefix))

    async def get_artist(self, artist_id: int) -> DiscogsFetched[DiscogsArtist]:
        self._call(f"artist:{artist_id}")
        return DiscogsFetched(
            self.artists[artist_id], raw(DiscogsEntityType.artist, artist_id, "/artists")
        )

    async def get_label(self, label_id: int) -> DiscogsFetched[DiscogsLabel]:
        self._call(f"label:{label_id}")
        return DiscogsFetched(
            self.labels[label_id], raw(DiscogsEntityType.label, label_id, "/labels")
        )

    async def get_master(self, master_id: int) -> DiscogsFetched[DiscogsMaster] | None:
        self._call(f"master:{master_id}")
        master = self.masters.get(master_id)
        if master is None:
            return None
        return DiscogsFetched(master, raw(DiscogsEntityType.master, master_id, "/masters"))

    async def get_release(self, release_id: int) -> DiscogsFetched[DiscogsRelease] | None:
        self._call(f"release:{release_id}")
        release = self.releases.get(release_id)
        if release is None:
            return None
        return DiscogsFetched(release, raw(DiscogsEntityType.release, release_id, "/releases"))

    @staticmethod
    def _page(pages: list[ListingPage], page: int) -> ListingPage | None:
        return pages[page - 1] if 1 <= page <= len(pages) else None

    async def artist_releases_page(
        self,
        artist_id: int,
        page: int,
        *,
        per_page: int = 100,  # noqa: ARG002
    ) -> ListingPage | None:
        self._call(f"artist_page:{artist_id}:{page}")
        return self._page(self.artist_pages.get(artist_id, []), page)

    async def label_releases_page(
        self,
        label_id: int,
        page: int,
        *,
        per_page: int = 100,  # noqa: ARG002
    ) -> ListingPage | None:
        self._call(f"label_page:{label_id}:{page}")
        return self._page(self.label_pages.get(label_id, []), page)

    async def master_versions_page(
        self,
        master_id: int,
        page: int,
        *,
        per_page: int = 100,  # noqa: ARG002
    ) -> ListingPage | None:
        self._call(f"versions:{master_id}:{page}")
        return self._page(self.versions.get(master_id, []), page)

    async def search(
        self, kind: DiscogsTarget, query: str, *, limit: int = 10
    ) -> list[DiscogsSearchHit]:
        self._call(f"search:{kind.value}:{query}")
        return [h for h in self.search_hits if h.kind is kind][:limit]
