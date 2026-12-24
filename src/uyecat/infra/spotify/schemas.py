"""Pydantic mirrors of the Spotify Web API response objects.

Field names and nullability follow the published OpenAPI schema. Fields the spec marks as
deprecated are optional here because Spotify omits them for apps created after 2024-11-27.
"""

from datetime import datetime
from typing import Any, get_args

from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined


class SpotifySchema(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _nulls_fall_back_to_defaults(cls, data: Any) -> Any:  # noqa: ANN401
        """Read an explicit ``null`` as "not provided" for any field that has a default.

        Spotify sends ``null`` in places the schema calls non-nullable: ``images`` on a
        playlist with no cover, ``name`` on a taken-down track or its album. Fields the
        schema already declares optional keep their ``None``.
        """
        if not isinstance(data, dict):
            return data
        replacements = {
            key: default
            for name, field in cls.model_fields.items()
            if data.get(key := field.alias or name, False) is None
            and not _accepts_none(field.annotation)
            and (default := _default_of(field)) is not _NO_DEFAULT
        }
        return {**data, **replacements} if replacements else data


_NO_DEFAULT = object()


def _accepts_none(annotation: Any) -> bool:  # noqa: ANN401
    return type(None) in get_args(annotation)


def _default_of(field: FieldInfo) -> Any:  # noqa: ANN401
    if field.default_factory is not None:
        return field.default_factory()  # type: ignore[call-arg]
    return _NO_DEFAULT if field.default is PydanticUndefined else field.default


class ExternalUrlsSchema(SpotifySchema):
    spotify: str | None = None


class FollowersSchema(SpotifySchema):
    href: str | None = None
    total: int | None = None


class ImageSchema(SpotifySchema):
    url: str
    height: int | None = None
    width: int | None = None


class CopyrightSchema(SpotifySchema):
    text: str = ""
    type: str = ""


class ExternalIdsSchema(SpotifySchema):
    isrc: str | None = None
    ean: str | None = None
    upc: str | None = None


class RestrictionSchema(SpotifySchema):
    reason: str | None = None


class SimplifiedArtistSchema(SpotifySchema):
    # Every nested object's id can be null once the entity leaves the catalog.
    id: str | None = None
    name: str = ""
    uri: str | None = None
    href: str | None = None
    external_urls: ExternalUrlsSchema | None = None


class ArtistSchema(SimplifiedArtistSchema):
    followers: FollowersSchema | None = None
    genres: tuple[str, ...] = ()
    images: tuple[ImageSchema, ...] = ()
    popularity: int | None = None


class AlbumBaseSchema(SpotifySchema):
    # Null on a track that has been removed from the catalog; such items are skipped.
    id: str | None = None
    name: str = ""
    album_type: str = "album"
    total_tracks: int = 0
    available_markets: tuple[str, ...] = ()
    external_urls: ExternalUrlsSchema | None = None
    href: str | None = None
    images: tuple[ImageSchema, ...] = ()
    release_date: str | None = None
    release_date_precision: str | None = None
    restrictions: RestrictionSchema | None = None
    uri: str | None = None
    artists: tuple[SimplifiedArtistSchema, ...] = ()


class SimplifiedAlbumSchema(AlbumBaseSchema):
    """An album as listings and searches return it."""


class LinkedTrackSchema(SpotifySchema):
    id: str | None = None
    uri: str | None = None
    href: str | None = None
    external_urls: ExternalUrlsSchema | None = None


class SimplifiedTrackSchema(SpotifySchema):
    id: str | None = None
    name: str = ""
    artists: tuple[SimplifiedArtistSchema, ...] = ()
    available_markets: tuple[str, ...] = ()
    disc_number: int = 1
    track_number: int = 1
    duration_ms: int = 0
    explicit: bool = False
    external_urls: ExternalUrlsSchema | None = None
    href: str | None = None
    is_playable: bool | None = None
    is_local: bool = False
    linked_from: LinkedTrackSchema | None = None
    restrictions: RestrictionSchema | None = None
    preview_url: str | None = None
    uri: str | None = None


class TrackSchema(SimplifiedTrackSchema):
    album: SimplifiedAlbumSchema | None = None
    external_ids: ExternalIdsSchema | None = None
    popularity: int | None = None


class PagingSchema[T](SpotifySchema):
    href: str | None = None
    limit: int = 0
    next: str | None = None
    offset: int = 0
    previous: str | None = None
    total: int = 0
    items: tuple[T, ...] = ()

    @field_validator("items", mode="before")
    @classmethod
    def _drop_null_items(cls, items: Any) -> Any:  # noqa: ANN401
        """One ``null`` must not fail the whole page; callers that count read the raw list."""
        return [item for item in items if item is not None] if isinstance(items, list) else items


class AlbumSchema(AlbumBaseSchema):
    copyrights: tuple[CopyrightSchema, ...] = ()
    external_ids: ExternalIdsSchema | None = None
    genres: tuple[str, ...] = ()
    label: str | None = None
    popularity: int | None = None
    tracks: PagingSchema[SimplifiedTrackSchema] | None = None


class SeveralArtistsSchema(SpotifySchema):
    artists: tuple[ArtistSchema | None, ...] = ()


class SeveralAlbumsSchema(SpotifySchema):
    albums: tuple[AlbumSchema | None, ...] = ()


class SeveralTracksSchema(SpotifySchema):
    tracks: tuple[TrackSchema | None, ...] = ()


class ArtistSearchSchema(SpotifySchema):
    artists: PagingSchema[ArtistSchema] | None = None


class AlbumSearchSchema(SpotifySchema):
    albums: PagingSchema[SimplifiedAlbumSchema] | None = None


class ApiErrorBodySchema(SpotifySchema):
    status: int | None = None
    message: str | None = None


class ApiErrorSchema(SpotifySchema):
    error: ApiErrorBodySchema | None = None


class CursorsSchema(SpotifySchema):
    after: str | None = None
    before: str | None = None


class CursorPagingArtistsSchema(SpotifySchema):
    href: str | None = None
    limit: int = 0
    next: str | None = None
    cursors: CursorsSchema | None = None
    total: int = 0
    items: tuple[ArtistSchema, ...] = ()


class FollowedArtistsSchema(SpotifySchema):
    artists: CursorPagingArtistsSchema | None = None


class SavedTrackSchema(SpotifySchema):
    added_at: datetime | None = None
    track: TrackSchema | None = None


class SavedAlbumSchema(SpotifySchema):
    added_at: datetime | None = None
    album: AlbumSchema | None = None


class PlaylistOwnerSchema(SpotifySchema):
    id: str | None = None
    display_name: str | None = None
    uri: str | None = None
    href: str | None = None
    external_urls: ExternalUrlsSchema | None = None


class PlaylistTracksRefSchema(SpotifySchema):
    href: str | None = None
    total: int = 0


def _renamed(data: Any, old: str, new: str) -> Any:  # noqa: ANN401
    """Read a key Spotify renamed (February 2026): the new one, else the old one."""
    if isinstance(data, dict) and data.get(new) is None and old in data:
        return {**data, new: data[old]}
    return data


class PlaylistSchema(SpotifySchema):
    id: str | None = None
    name: str = ""
    description: str | None = None
    collaborative: bool = False
    public: bool | None = None
    snapshot_id: str | None = None
    owner: PlaylistOwnerSchema | None = None
    images: tuple[ImageSchema, ...] = ()
    # Was ``tracks``. May be absent altogether for other people's playlists.
    items: PlaylistTracksRefSchema | None = None
    uri: str | None = None
    href: str | None = None
    external_urls: ExternalUrlsSchema | None = None

    @model_validator(mode="before")
    @classmethod
    def _items_was_tracks(cls, data: Any) -> Any:  # noqa: ANN401
        return _renamed(data, "tracks", "items")


class PlaylistItemSchema(SpotifySchema):
    added_at: datetime | None = None
    added_by: PlaylistOwnerSchema | None = None
    is_local: bool = False
    # Was ``track``. Episodes come through here too; anything without a track id is dropped.
    item: TrackSchema | None = None

    @model_validator(mode="before")
    @classmethod
    def _item_was_track(cls, data: Any) -> Any:  # noqa: ANN401
        # A null value is a removed track; no key at all means the shape changed again, and
        # reading that as "removed" would erase the stored playlist.
        if isinstance(data, dict) and "item" not in data and "track" not in data:
            raise ValueError("entry has neither `item` nor `track`")
        return _renamed(data, "track", "item")


class CurrentUserSchema(SpotifySchema):
    id: str
    display_name: str | None = None
