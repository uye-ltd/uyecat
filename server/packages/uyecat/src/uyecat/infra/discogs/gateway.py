from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError

from uyecat.domain.discogs import (
    DiscogsArtist,
    DiscogsEntityType,
    DiscogsFetched,
    DiscogsLabel,
    DiscogsRawPayload,
    DiscogsRelease,
    DiscogsSearchHit,
    DiscogsTarget,
    ListingPage,
)
from uyecat.infra.discogs import (
    mappers,
)
from uyecat.infra.discogs.client import (
    DiscogsHttpClient,
)
from uyecat.infra.discogs.errors import (
    DiscogsApiError,
    DiscogsNotFoundError,
)
from uyecat.infra.discogs.schemas import (
    ArtistReleasesSchema,
    ArtistSchema,
    LabelReleasesSchema,
    LabelSchema,
    ReleaseSchema,
    SearchSchema,
    VersionsSchema,
)

log = structlog.get_logger(__name__)

# The most the API serves per page.
MAX_PER_PAGE = 100


def _parse[S: BaseModel](schema: type[S], payload: dict[str, Any], path: str) -> S:
    """Validate a response; an unexpected shape is an API error, not a crash."""
    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        fields = ", ".join(".".join(map(str, error["loc"])) for error in exc.errors())
        raise DiscogsApiError(200, f"unexpected response shape: {fields}", path) from exc


class DiscogsPayloadReader:
    """Reads a stored response back, as ``DiscogsApiGateway`` reads a fresh one."""

    def decode(
        self, payload: DiscogsRawPayload
    ) -> DiscogsArtist | DiscogsLabel | DiscogsRelease | None:
        data, path = payload.payload, payload.endpoint
        value: DiscogsArtist | DiscogsLabel | DiscogsRelease
        try:
            match payload.entity_type:
                case DiscogsEntityType.artist:
                    value = mappers.artist(_parse(ArtistSchema, data, path))
                case DiscogsEntityType.label:
                    value = mappers.label(_parse(LabelSchema, data, path))
                case DiscogsEntityType.release:
                    value = mappers.release(_parse(ReleaseSchema, data, path))
                case DiscogsEntityType.master:
                    return None
        except DiscogsApiError:
            return None
        return value if value.id == payload.entity_id else None


class DiscogsApiGateway:
    """Reads the Discogs API and maps it onto domain entities."""

    def __init__(
        self,
        client: DiscogsHttpClient,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._clock = clock

    def _raw(
        self, entity_type: DiscogsEntityType, entity_id: int, path: str, payload: dict[str, Any]
    ) -> DiscogsRawPayload:
        return DiscogsRawPayload(
            entity_type=entity_type,
            entity_id=entity_id,
            endpoint=path,
            payload=payload,
            fetched_at=self._clock(),
        )

    async def get_artist(self, artist_id: int) -> DiscogsFetched[DiscogsArtist]:
        path = f"/artists/{artist_id}"
        payload = await self._client.get(path)
        value = mappers.artist(_parse(ArtistSchema, payload, path))
        return DiscogsFetched(value, self._raw(DiscogsEntityType.artist, value.id, path, payload))

    async def get_label(self, label_id: int) -> DiscogsFetched[DiscogsLabel]:
        path = f"/labels/{label_id}"
        payload = await self._client.get(path)
        value = mappers.label(_parse(LabelSchema, payload, path))
        return DiscogsFetched(value, self._raw(DiscogsEntityType.label, value.id, path, payload))

    async def get_release(self, release_id: int) -> DiscogsFetched[DiscogsRelease] | None:
        path = f"/releases/{release_id}"
        try:
            payload = await self._client.get(path)
        except DiscogsNotFoundError:
            return None
        value = mappers.release(_parse(ReleaseSchema, payload, path))
        return DiscogsFetched(value, self._raw(DiscogsEntityType.release, value.id, path, payload))

    async def _page[S: BaseModel](
        self, schema: type[S], path: str, page: int, per_page: int
    ) -> S | None:
        params = {"page": page, "per_page": min(per_page, MAX_PER_PAGE)}
        try:
            payload = await self._client.get(path, params)
        except DiscogsNotFoundError:
            return None
        return _parse(schema, payload, path)

    async def artist_releases_page(
        self, artist_id: int, page: int, *, per_page: int = MAX_PER_PAGE
    ) -> ListingPage | None:
        parsed = await self._page(
            ArtistReleasesSchema, f"/artists/{artist_id}/releases", page, per_page
        )
        return mappers.artist_listing(parsed) if parsed else None

    async def label_releases_page(
        self, label_id: int, page: int, *, per_page: int = MAX_PER_PAGE
    ) -> ListingPage | None:
        parsed = await self._page(
            LabelReleasesSchema, f"/labels/{label_id}/releases", page, per_page
        )
        return mappers.label_listing(parsed) if parsed else None

    async def master_versions_page(
        self, master_id: int, page: int, *, per_page: int = MAX_PER_PAGE
    ) -> ListingPage | None:
        parsed = await self._page(VersionsSchema, f"/masters/{master_id}/versions", page, per_page)
        return mappers.versions_listing(parsed) if parsed else None

    async def search(
        self, kind: DiscogsTarget, query: str, *, limit: int = 10
    ) -> list[DiscogsSearchHit]:
        payload = await self._client.get(
            "/database/search",
            {"q": query, "type": kind.value, "per_page": min(max(limit, 1), MAX_PER_PAGE)},
        )
        results = _parse(SearchSchema, payload, "/database/search").results[:limit]
        return [
            DiscogsSearchHit(
                id=r.id,
                kind=kind,
                title=r.title,
                year=str(r.year) if r.year else "",
                country=r.country,
                thumb=r.thumb,
            )
            for r in results
        ]
