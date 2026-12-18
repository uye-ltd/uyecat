"""Translate Spotify response schemas into domain entities."""

from collections.abc import Iterable
from datetime import date
from typing import Any

from spotify_scraper.domain.models import (
    Album,
    AlbumGroup,
    AlbumType,
    Artist,
    ArtistCredit,
    Copyright,
    DataSource,
    ExternalIds,
    Image,
    Playlist,
    ReleaseDatePrecision,
    RestrictionReason,
    SourceId,
    Track,
)
from spotify_scraper.infra.spotify.schemas import (
    AlbumBaseSchema,
    AlbumSchema,
    ArtistSchema,
    ExternalIdsSchema,
    ExternalUrlsSchema,
    ImageSchema,
    PlaylistSchema,
    RestrictionSchema,
    SimplifiedAlbumSchema,
    SimplifiedArtistSchema,
    SimplifiedTrackSchema,
    TrackSchema,
)

_YEAR_LENGTH = 4
_YEAR_MONTH_LENGTH = 7


def _spotify_url(urls: ExternalUrlsSchema | None) -> str | None:
    return urls.spotify if urls else None


def source_id_of(schema: AlbumBaseSchema) -> SourceId:
    """Build just the identity of a hit, which is all a simplified object is wanted for."""
    return _source_id(schema.id or "", schema.uri, schema.href, schema.external_urls)


def _source_id(
    value: str,
    uri: str | None,
    href: str | None,
    urls: ExternalUrlsSchema | None,
) -> SourceId:
    return SourceId(
        value=value,
        source=DataSource.spotify,
        uri=uri,
        href=href,
        external_url=_spotify_url(urls),
    )


def _images(images: tuple[ImageSchema, ...]) -> tuple[Image, ...]:
    return tuple(Image(url=i.url, width=i.width, height=i.height) for i in images)


def _external_ids(ids: ExternalIdsSchema | None) -> ExternalIds:
    if ids is None:
        return ExternalIds()
    return ExternalIds(isrc=ids.isrc, ean=ids.ean, upc=ids.upc)


def _restriction(restrictions: RestrictionSchema | None) -> RestrictionReason | None:
    if restrictions is None or restrictions.reason is None:
        return None
    return _coerce(RestrictionReason, restrictions.reason, RestrictionReason.unknown)


def _coerce[E: RestrictionReason | AlbumType | AlbumGroup | ReleaseDatePrecision](
    enum: type[E],
    value: str,
    fallback: E,
) -> E:
    """Map an API string onto an enum, tolerating values added after this release."""
    try:
        return enum(value)
    except ValueError:
        return fallback


def parse_release_date(raw: str | None, precision: str | None) -> date | None:
    """Normalise a partial Spotify release date to the first day of its period."""
    if not raw:
        return None
    parts = raw.split("-")
    try:
        year = int(parts[0])
        month = int(parts[1]) if len(parts) > 1 else 1
        day = int(parts[2]) if len(parts) > 2 else 1  # noqa: PLR2004
        if precision == ReleaseDatePrecision.year:
            month, day = 1, 1
        elif precision == ReleaseDatePrecision.month:
            day = 1
        return date(year, month, day)
    except ValueError:
        return None


def infer_precision(raw: str | None, declared: str | None) -> ReleaseDatePrecision | None:
    """Prefer the declared precision; fall back to the shape of the raw date string."""
    if declared:
        return _coerce(ReleaseDatePrecision, declared, ReleaseDatePrecision.day)
    if not raw:
        return None
    if len(raw) == _YEAR_LENGTH:
        return ReleaseDatePrecision.year
    if len(raw) == _YEAR_MONTH_LENGTH:
        return ReleaseDatePrecision.month
    return ReleaseDatePrecision.day


def to_artist_credit(schema: SimplifiedArtistSchema) -> ArtistCredit | None:
    """Build a credit; returns ``None`` when the artist carries no ID."""
    if not schema.id:
        return None
    return ArtistCredit(
        source_id=_source_id(schema.id, schema.uri, schema.href, schema.external_urls),
        name=schema.name,
    )


def to_artist_credits(schemas: Iterable[SimplifiedArtistSchema]) -> tuple[ArtistCredit, ...]:
    """Map credited artists, dropping any the API could not identify."""
    mapped = (to_artist_credit(schema) for schema in schemas)
    return tuple(credit for credit in mapped if credit is not None)


def artist_schema(payload: dict[str, Any]) -> ArtistSchema:
    """Parse a raw artist payload; a small shim so callers need not import the schema."""
    return ArtistSchema.model_validate(payload)


def to_playlist(schema: PlaylistSchema) -> Playlist | None:
    """Build a playlist; returns ``None`` when the payload carries no ID."""
    if not schema.id:
        return None
    owner = schema.owner
    return Playlist(
        source_id=_source_id(schema.id, schema.uri, schema.href, schema.external_urls),
        name=schema.name,
        description=schema.description,
        owner_id=owner.id if owner else None,
        owner_name=owner.display_name if owner else None,
        public=schema.public,
        collaborative=schema.collaborative,
        snapshot_id=schema.snapshot_id,
        total_tracks=schema.tracks.total if schema.tracks else 0,
        images=_images(schema.images),
    )


def to_artist(schema: ArtistSchema) -> Artist | None:
    """Build an artist; returns ``None`` when the payload carries no ID."""
    if not schema.id:
        return None
    return Artist(
        source_id=_source_id(schema.id, schema.uri, schema.href, schema.external_urls),
        name=schema.name,
        popularity=schema.popularity,
        followers_total=schema.followers.total if schema.followers else None,
        genres=schema.genres,
        images=_images(schema.images),
    )


def to_album(schema: AlbumBaseSchema) -> Album | None:
    """Build an album; returns ``None`` when the release carries no ID.

    Spotify does that for a track pulled from the catalog, which shows up inside playlists.
    """
    if not schema.id:
        return None
    full = schema if isinstance(schema, AlbumSchema) else None
    precision = infer_precision(schema.release_date, schema.release_date_precision)
    source_id = _source_id(schema.id, schema.uri, schema.href, schema.external_urls)
    paging = full.tracks if full else None
    return Album(
        source_id=source_id,
        name=schema.name,
        album_type=_coerce(AlbumType, schema.album_type, AlbumType.album),
        total_tracks=schema.total_tracks,
        release_date_raw=schema.release_date,
        release_date=parse_release_date(schema.release_date, precision),
        release_date_precision=precision,
        label=full.label if full else None,
        popularity=full.popularity if full else None,
        restriction_reason=_restriction(schema.restrictions),
        external_ids=_external_ids(full.external_ids if full else None),
        images=_images(schema.images),
        artists=to_artist_credits(schema.artists),
        copyrights=tuple(Copyright(text=c.text, type=c.type) for c in full.copyrights)
        if full
        else (),
        available_markets=schema.available_markets,
        # A full album payload already carries its first page of tracks. Dropping them
        # would mean paying for /albums/{id}/tracks to re-read what we were just handed.
        tracks=tuple(
            track
            for item in (paging.items if paging else ())
            if (track := to_track(item, source_id)) is not None
        ),
        tracks_total=paging.total if paging else None,
    )


def to_album_group(schema: SimplifiedAlbumSchema, album: Album) -> AlbumGroup:
    """Use the explicit ``album_group`` when present, else fall back to the album type."""
    if schema.album_group:
        return _coerce(AlbumGroup, schema.album_group, AlbumGroup.album)
    return _coerce(AlbumGroup, album.album_type.value, AlbumGroup.album)


def to_track(schema: SimplifiedTrackSchema, album_source_id: SourceId) -> Track | None:
    """Build a track; returns ``None`` for local files, which carry no Spotify ID."""
    if not schema.id:
        return None
    full = schema if isinstance(schema, TrackSchema) else None
    return Track(
        source_id=_source_id(schema.id, schema.uri, schema.href, schema.external_urls),
        album_source_id=album_source_id,
        present_fields=_track_fields(schema),
        name=schema.name,
        disc_number=schema.disc_number,
        track_number=schema.track_number,
        duration_ms=schema.duration_ms,
        explicit=schema.explicit,
        is_local=schema.is_local,
        is_playable=schema.is_playable,
        restriction_reason=_restriction(schema.restrictions),
        popularity=full.popularity if full else None,
        preview_url=schema.preview_url,
        external_ids=_external_ids(full.external_ids if full else None),
        artists=to_artist_credits(schema.artists),
        available_markets=schema.available_markets,
        linked_from_id=schema.linked_from.id if schema.linked_from else None,
        album=to_album(full.album) if full and full.album else None,
    )


def _track_fields(schema: SimplifiedTrackSchema) -> frozenset[str]:
    fields = set(schema.model_fields_set)
    for upstream, column in (
        ("restrictions", "restriction_reason"),
        ("linked_from", "linked_from_id"),
    ):
        if upstream in fields:
            fields.add(column)
    if "external_ids" in fields and isinstance(schema, TrackSchema):
        external = schema.external_ids
        fields.update(external.model_fields_set if external is not None else ("isrc", "ean", "upc"))
    return frozenset(fields)
