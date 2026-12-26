"""SQLAlchemy mapping of the Spotify catalog.

Primary keys are surrogate ``bigserial`` values; provider ids live in the ``*_external_ids``
tables. Child collections (images, copyrights, credits, markets) are replaced wholesale when
their parent is re-scraped. Every table lives in the ``spotify`` schema but the task journal,
which all sources share and which lives in ``ops``; native enum types stay in ``public``.
"""

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uyecat.domain.models import (
    TASK_KINDS,
    AlbumGroup,
    AlbumType,
    DataSource,
    EntityType,
    ReleaseDatePrecision,
    RestrictionReason,
    TaskEntityRole,
    TaskStatus,
)

SPOTIFY_SCHEMA = "spotify"
OPS_SCHEMA = "ops"

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

_album_type = Enum(AlbumType, name="album_type", native_enum=True)
_album_group = Enum(AlbumGroup, name="album_group", native_enum=True)
_release_precision = Enum(ReleaseDatePrecision, name="release_date_precision", native_enum=True)
_restriction_reason = Enum(RestrictionReason, name="restriction_reason", native_enum=True)
_entity_type = Enum(EntityType, name="entity_type", native_enum=True)
_data_source = Enum(DataSource, name="data_source", native_enum=True)
_task_status = Enum(TaskStatus, name="task_status", native_enum=True)
_task_entity_role = Enum(TaskEntityRole, name="task_entity_role", native_enum=True)


class Base(DeclarativeBase):
    metadata = MetaData(schema=SPOTIFY_SCHEMA, naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


def _artist_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("artists.id", ondelete="CASCADE"), primary_key=True)


def _album_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("albums.id", ondelete="CASCADE"), primary_key=True)


def _surrogate_pk() -> Mapped[int]:
    return mapped_column(BigInteger, primary_key=True, autoincrement=True)


class ArtistRow(TimestampMixin, Base):
    """Provider-independent artist. Provider ids live in ``artist_external_ids``.

    A row can be minted by the identity resolver before anything is known about it, so the
    descriptive columns carry defaults; ``is_stub`` says whether they have been filled in.
    """

    __tablename__ = "artists"

    id: Mapped[int] = _surrogate_pk()
    name: Mapped[str] = mapped_column(Text, server_default="")
    popularity: Mapped[int | None] = mapped_column(SmallInteger)
    followers_total: Mapped[int | None] = mapped_column(Integer)
    # True until a full fetch fills the row in; a freshly minted identity row starts as one.
    is_stub: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_artists_name", "name"),)


class ArtistExternalIdRow(Base):
    """One artist as known to one provider. The identity-resolution table."""

    __tablename__ = "artist_external_ids"

    source: Mapped[DataSource] = mapped_column(_data_source, primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    artist_id: Mapped[int] = mapped_column(ForeignKey("artists.id", ondelete="CASCADE"))
    uri: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None] = mapped_column(Text)
    external_url: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("artist_id", "source", name="uq_artist_external_ids_one"),)


class GenreRow(Base):
    __tablename__ = "genres"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, unique=True)


class ArtistGenreRow(Base):
    __tablename__ = "artist_genres"

    artist_id: Mapped[int] = _artist_fk()
    genre_id: Mapped[int] = mapped_column(
        ForeignKey("genres.id", ondelete="CASCADE"), primary_key=True
    )


class ArtistImageRow(Base):
    __tablename__ = "artist_images"

    artist_id: Mapped[int] = _artist_fk()
    url: Mapped[str] = mapped_column(Text, primary_key=True)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(SmallInteger, default=0)


class AlbumRow(TimestampMixin, Base):
    __tablename__ = "albums"

    id: Mapped[int] = _surrogate_pk()
    name: Mapped[str] = mapped_column(Text, server_default="")
    # Null only between the identity row being minted and its attributes landing.
    album_type: Mapped[AlbumType | None] = mapped_column(_album_type)
    total_tracks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    release_date_raw: Mapped[str | None] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(Date)
    release_date_precision: Mapped[ReleaseDatePrecision | None] = mapped_column(_release_precision)
    label: Mapped[str | None] = mapped_column(Text)
    popularity: Mapped[int | None] = mapped_column(SmallInteger)
    restriction_reason: Mapped[RestrictionReason | None] = mapped_column(_restriction_reason)
    isrc: Mapped[str | None] = mapped_column(Text)
    ean: Mapped[str | None] = mapped_column(Text)
    upc: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_albums_release_date", "release_date"),)


class AlbumExternalIdRow(Base):
    __tablename__ = "album_external_ids"

    source: Mapped[DataSource] = mapped_column(_data_source, primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"))
    uri: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None] = mapped_column(Text)
    external_url: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("album_id", "source", name="uq_album_external_ids_one"),)


class AlbumImageRow(Base):
    __tablename__ = "album_images"

    album_id: Mapped[int] = _album_fk()
    url: Mapped[str] = mapped_column(Text, primary_key=True)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(SmallInteger, default=0)


class AlbumCopyrightRow(Base):
    __tablename__ = "album_copyrights"

    album_id: Mapped[int] = _album_fk()
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)


class AlbumArtistRow(Base):
    """Artists credited on the release itself."""

    __tablename__ = "album_artists"

    album_id: Mapped[int] = _album_fk()
    artist_id: Mapped[int] = _artist_fk()
    position: Mapped[int] = mapped_column(SmallInteger, default=0)

    __table_args__ = (Index("ix_album_artists_artist_id", "artist_id"),)


class ArtistAlbumRow(Base):
    """Edge from ``/artists/{id}/albums``, qualified by ``album_group``."""

    __tablename__ = "artist_albums"

    artist_id: Mapped[int] = _artist_fk()
    album_id: Mapped[int] = _album_fk()
    album_group: Mapped[AlbumGroup] = mapped_column(_album_group)

    __table_args__ = (Index("ix_artist_albums_album_id", "album_id"),)


class AlbumMarketRow(Base):
    __tablename__ = "album_markets"

    album_id: Mapped[int] = _album_fk()
    market: Mapped[str] = mapped_column(Text, primary_key=True)


class TrackRow(TimestampMixin, Base):
    __tablename__ = "tracks"

    id: Mapped[int] = _surrogate_pk()
    # The album the track was last written with; `album_tracks` has every album that lists it.
    # Null only between the identity row being minted and its attributes landing.
    album_id: Mapped[int | None] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text, server_default="")
    disc_number: Mapped[int] = mapped_column(SmallInteger, default=1)
    track_number: Mapped[int] = mapped_column(SmallInteger, default=1)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    explicit: Mapped[bool] = mapped_column(Boolean, default=False)
    is_local: Mapped[bool] = mapped_column(Boolean, default=False)
    is_playable: Mapped[bool | None] = mapped_column(Boolean)
    restriction_reason: Mapped[RestrictionReason | None] = mapped_column(_restriction_reason)
    popularity: Mapped[int | None] = mapped_column(SmallInteger)
    preview_url: Mapped[str | None] = mapped_column(Text)
    isrc: Mapped[str | None] = mapped_column(Text)
    ean: Mapped[str | None] = mapped_column(Text)
    upc: Mapped[str | None] = mapped_column(Text)
    # Track relinking may point at a track outside the scraped set, so this is not a foreign key.
    linked_from_id: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_tracks_album_id", "album_id"),
        Index("ix_tracks_isrc", "isrc"),
    )


class AlbumTrackRow(Base):
    """Which albums list which tracks. Links accumulate, unlike the child collections.

    One track id may be on several albums. The numbers are not part of the key: a substitute may
    carry those it has on its own release, so two tracks of an album can share a position.
    """

    __tablename__ = "album_tracks"

    album_id: Mapped[int] = _album_fk()
    track_id: Mapped[int] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True
    )
    disc_number: Mapped[int] = mapped_column(SmallInteger, default=1)
    track_number: Mapped[int] = mapped_column(SmallInteger, default=1)

    __table_args__ = (Index("ix_album_tracks_track_id", "track_id"),)


class RateLimitRow(Base):
    """The newest refusal per endpoint group.

    One row per group, replaced on each observation: an older refusal tells us nothing once
    a newer one exists, and the allowance itself is never reported by the API.
    """

    __tablename__ = "rate_limits"

    endpoint_group: Mapped[str] = mapped_column(Text, primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text)
    resets_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PlaylistRow(TimestampMixin, Base):
    __tablename__ = "playlists"

    id: Mapped[int] = _surrogate_pk()
    name: Mapped[str] = mapped_column(Text, server_default="")
    description: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[str | None] = mapped_column(Text)
    owner_name: Mapped[str | None] = mapped_column(Text)
    public: Mapped[bool | None] = mapped_column(Boolean)
    collaborative: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    snapshot_id: Mapped[str | None] = mapped_column(Text)
    # The snapshot whose items are actually stored, as opposed to the one last seen in a
    # listing. Only `mark_playlist_items_fetched` writes it, and only once the items are
    # committed, so a run that died mid-playlist leaves it behind and gets redone.
    items_snapshot_id: Mapped[str | None] = mapped_column(Text)
    items_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total_tracks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_playlists_owner_id", "owner_id"),)


class PlaylistExternalIdRow(Base):
    __tablename__ = "playlist_external_ids"

    source: Mapped[DataSource] = mapped_column(_data_source, primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    playlist_id: Mapped[int] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"))
    uri: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None] = mapped_column(Text)
    external_url: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("playlist_id", "source", name="uq_playlist_external_ids_one"),
    )


class PlaylistImageRow(Base):
    __tablename__ = "playlist_images"

    playlist_id: Mapped[int] = mapped_column(
        ForeignKey("playlists.id", ondelete="CASCADE"), primary_key=True
    )
    url: Mapped[str] = mapped_column(Text, primary_key=True)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(SmallInteger, default=0)


class PlaylistTrackRow(Base):
    """A playlist's contents, replaced wholesale when the playlist is re-scraped."""

    __tablename__ = "playlist_tracks"

    playlist_id: Mapped[int] = mapped_column(
        ForeignKey("playlists.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    track_id: Mapped[int] = mapped_column(ForeignKey("tracks.id", ondelete="CASCADE"))
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    added_by_id: Mapped[str | None] = mapped_column(Text)
    is_local: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    __table_args__ = (Index("ix_playlist_tracks_track_id", "track_id"),)


class TrackExternalIdRow(Base):
    __tablename__ = "track_external_ids"

    source: Mapped[DataSource] = mapped_column(_data_source, primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    track_id: Mapped[int] = mapped_column(ForeignKey("tracks.id", ondelete="CASCADE"))
    uri: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None] = mapped_column(Text)
    external_url: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("track_id", "source", name="uq_track_external_ids_one"),)


class TrackArtistRow(Base):
    __tablename__ = "track_artists"

    track_id: Mapped[int] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True
    )
    artist_id: Mapped[int] = _artist_fk()
    position: Mapped[int] = mapped_column(SmallInteger, default=0)

    __table_args__ = (Index("ix_track_artists_artist_id", "artist_id"),)


class TrackMarketRow(Base):
    __tablename__ = "track_markets"

    track_id: Mapped[int] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), primary_key=True
    )
    market: Mapped[str] = mapped_column(Text, primary_key=True)


class RawPayloadRow(Base):
    """Verbatim API responses, so new fields can be backfilled without re-scraping."""

    __tablename__ = "raw_payloads"

    row_id: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    source: Mapped[DataSource] = mapped_column(
        _data_source, primary_key=True, server_default=text("'spotify'::data_source")
    )
    __table_args__ = (Index("ix_raw_payloads_fetched_at_row_id", "fetched_at", "row_id"),)

    entity_type: Mapped[EntityType] = mapped_column(_entity_type, primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text, primary_key=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OAuthTokenRow(Base):
    """The user's authorization, one row per app.

    Stored in the same database as the catalog so a container picks it up with no extra
    mounting. `db reset` deliberately carries it across; `auth logout` is how you clear it.
    """

    __tablename__ = "oauth_tokens"

    client_id: Mapped[str] = mapped_column(Text, primary_key=True)
    access_token: Mapped[str] = mapped_column(Text)
    refresh_token: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    obtained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Of the login, not of the last renewal: what the interface says of it.
    display_name: Mapped[str | None] = mapped_column(Text)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    renewal_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SpotifyLoginRow(Base):
    """A login of the web client that waits for Spotify to send the user back. Single use."""

    __tablename__ = "spotify_logins"
    __table_args__ = ({"schema": OPS_SCHEMA},)

    state: Mapped[str] = mapped_column(Text, primary_key=True)
    verifier: Mapped[str] = mapped_column(Text)
    # Who started it: the subject of the access token.
    user: Mapped[str] = mapped_column("user_subject", Text)
    redirect_uri: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def one_of(column: str, values: Iterable[str]) -> str:
    return f"{column} IN ({', '.join(f"'{value}'" for value in values)})"


_SOURCE_KINDS = " OR ".join(
    f"(source = '{source}' AND {one_of('kind', kinds)})" for source, kinds in TASK_KINDS.items()
)


class TaskRow(Base):
    """One job of any source.

    ``target`` and ``params`` are interpreted according to ``source`` and ``kind``. A CHECK says
    which kinds a source has, so a task no command could resume cannot be stored.
    """

    __tablename__ = "tasks"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Composite jobs will hang per-item subtasks off this; flat runs leave it NULL.
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("ops.tasks.id", ondelete="CASCADE"))
    status: Mapped[TaskStatus] = mapped_column(_task_status)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counters: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict)
    attempt_counters: Mapped[dict[str, int]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(one_of("source", TASK_KINDS), name="source"),
        CheckConstraint(_SOURCE_KINDS, name="source_kind"),
        Index("ix_tasks_kind_started_at", "kind", "started_at"),
        Index("ix_tasks_source_kind_started_at", "source", "kind", "started_at"),
        Index("ix_tasks_target", "target"),
        Index("ix_tasks_params", "params", postgresql_using="gin"),
        {"schema": OPS_SCHEMA},
    )


class TaskEntityRow(Base):
    """Which task saw which entity.

    Append-only history, NOT a child collection of the entity: an entity upsert must never
    delete rows here, so a later task can never erase the provenance of an earlier one. The
    only removal is the cascade from deleting the task itself. Writes go through
    ``ON CONFLICT DO UPDATE SET last_seen_at``, leaving ``first_seen_at`` untouched.
    """

    __tablename__ = "task_entities"

    task_id: Mapped[UUID] = mapped_column(
        ForeignKey("ops.tasks.id", ondelete="CASCADE"), primary_key=True
    )
    entity_type: Mapped[EntityType] = mapped_column(_entity_type, primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role: Mapped[TaskEntityRole] = mapped_column(_task_entity_role)
    # When the entity entered the collection, where the provider says so.
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_task_entities_entity_type_entity_id", "entity_type", "entity_id"),
        Index("ix_task_entities_role", "role"),
        Index("ix_task_entities_added_at", "added_at"),
    )


class SourceTaskEntityMixin:
    """``task_entities`` of a source keyed by its own numeric ids. The rules are the same.

    ``entity_id`` is an id of the source, not a foreign key: the table is polymorphic.
    """

    task_id: Mapped[UUID] = mapped_column(
        ForeignKey("ops.tasks.id", ondelete="CASCADE"), primary_key=True
    )
    entity_type: Mapped[str] = mapped_column(Text, primary_key=True)
    entity_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    role: Mapped[str] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CatalogCompletionRow(Base):
    __tablename__ = "catalog_completions"

    artist_id: Mapped[int] = mapped_column(
        ForeignKey("artists.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[DataSource] = mapped_column(_data_source, primary_key=True)
    profile: Mapped[str] = mapped_column(Text, primary_key=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AlbumCompletionRow(Base):
    """When an album was last stored in full, per ``AlbumProfile``.

    ``albums.fetched_at`` cannot say that: it does not tell which tracks came with the album.
    """

    __tablename__ = "album_completions"

    album_id: Mapped[int] = mapped_column(
        ForeignKey("albums.id", ondelete="CASCADE"), primary_key=True
    )
    profile: Mapped[str] = mapped_column(Text, primary_key=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
