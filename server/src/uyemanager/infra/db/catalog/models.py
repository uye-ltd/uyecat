"""SQLAlchemy mapping of the unified catalog, in the ``catalog`` schema.

Three kinds of tables live here:

- **Built** by ``catalog build``: everything not named below. A build writes the rows that differ
  (``differences.py``), in one transaction, so readers never wait. Ids survive it
  (``app/catalog_content.py`` says how), but a merge retires one, so keep a source key when a
  lasting reference is needed. ``tracks`` and the other ``track*`` tables hold Spotify and
  Bandcamp data only, never Discogs data, because they are for display.
- **Kept**: ``match_decisions``, the user's word on pairs of source entities. It names source
  keys, never catalog ids, has no foreign key to the built tables, and a build only reads it.
- **About the build**: ``changes`` and ``build_state``, which say whether another one is due.

Source keys are text; ``domain/catalog.py`` lists their forms. There is deliberately no foreign
key to the source schemas: the catalog can be dropped and rebuilt without them noticing.

**Links.** Every source entity in the catalog has exactly one link whose status is ``auto`` or
``confirmed``: the entity it belongs to. ``pending`` rows come on top: ``source_key`` *might*
also be the entity given, because of ``(matched_source, matched_key)``. They join nothing, and
that pair of keys is what a decision about the suggestion must name.
"""

from datetime import datetime

from sqlalchemy import (
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import SchemaItem

from uyemanager.infra.db.models import (
    Base,
)

CATALOG_SCHEMA = "catalog"

_SOURCES = "IN ('spotify', 'discogs', 'bandcamp')"
# The sources whose data may be displayed.
_SHOWN_SOURCES = "IN ('spotify', 'bandcamp')"


def _schema() -> dict[str, str]:
    return {"schema": CATALOG_SCHEMA}


def _serial() -> Mapped[int]:
    return mapped_column(BigInteger, primary_key=True, autoincrement=True)


def _added_at() -> Mapped[datetime]:
    """When the first of its source entities was first seen."""
    return mapped_column(DateTime(timezone=True))


def _words_index(table: str, column: str) -> Index:
    """Search a name by its words, as the interface asks.

    Its companion ``ix_<table>_folded``, which orders by name, is in revision ``ab1200000025``
    alone: reflection loses the collation of an expression, so autogenerate cannot compare it.
    """
    return Index(
        f"ix_{table}_words",
        text(f"to_tsvector('simple', published.search_words({column}))"),
        postgresql_using="gin",
    )


class CatalogArtistRow(Base):
    __tablename__ = "artists"

    id: Mapped[int] = _serial()
    name: Mapped[str] = mapped_column(Text)
    added_at: Mapped[datetime] = _added_at()

    __table_args__ = (
        CheckConstraint("name <> ''", name="name"),
        Index("ix_artists_added_at", "added_at", "id"),
        _words_index("artists", "name"),
        _schema(),
    )


class CatalogLabelRow(Base):
    __tablename__ = "labels"

    id: Mapped[int] = _serial()
    name: Mapped[str] = mapped_column(Text)
    added_at: Mapped[datetime] = _added_at()

    __table_args__ = (
        CheckConstraint("name <> ''", name="name"),
        Index("ix_labels_added_at", "added_at", "id"),
        _words_index("labels", "name"),
        _schema(),
    )


class CatalogGroupRow(Base):
    """An album as a work, whatever the number of its editions."""

    __tablename__ = "release_groups"

    id: Mapped[int] = _serial()
    title: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    # The earliest year known to any source.
    year: Mapped[int | None] = mapped_column(SmallInteger)
    added_at: Mapped[datetime] = _added_at()

    __table_args__ = (
        CheckConstraint("title <> ''", name="title"),
        CheckConstraint("type IN ('album', 'ep', 'single', 'compilation', 'unknown')", name="type"),
        Index("ix_release_groups_added_at", "added_at", "id"),
        _words_index("release_groups", "title"),
        _schema(),
    )


class CatalogReleaseRow(Base):
    """One edition. Columns known to a single source are copied from it, or empty."""

    __tablename__ = "releases"

    id: Mapped[int] = _serial()
    group_id: Mapped[int] = mapped_column(
        ForeignKey("catalog.release_groups.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(SmallInteger)
    # As the source writes it: "1999", "1999-05" or a full date.
    released: Mapped[str | None] = mapped_column(Text)
    barcode: Mapped[str | None] = mapped_column(Text)
    # Discogs.
    country: Mapped[str | None] = mapped_column(Text)
    formats: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    # Spotify.
    popularity: Mapped[int | None] = mapped_column(SmallInteger)
    cover_url: Mapped[str | None] = mapped_column(Text)
    # Bandcamp.
    buy_url: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    added_at: Mapped[datetime] = _added_at()

    __table_args__ = (
        CheckConstraint("title <> ''", name="title"),
        Index("ix_releases_group_id", "group_id"),
        Index("ix_releases_added_at", "added_at", "id"),
        _schema(),
    )


class CatalogGroupArtistRow(Base):
    """``main`` is credited for the group, ``appearance`` is only heard on it.

    ``artist_id`` is NULL for a credit that names nobody, such as "Various".
    """

    __tablename__ = "group_artists"

    group_id: Mapped[int] = mapped_column(
        ForeignKey("catalog.release_groups.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    artist_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog.artists.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("role IN ('main', 'appearance')", name="role"),
        UniqueConstraint("group_id", "artist_id", name="uq_group_artists_artist"),
        Index("ix_group_artists_artist_id", "artist_id"),
        _schema(),
    )


class CatalogReleaseLabelRow(Base):
    __tablename__ = "release_labels"

    release_id: Mapped[int] = mapped_column(
        ForeignKey("catalog.releases.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    label_id: Mapped[int] = mapped_column(ForeignKey("catalog.labels.id", ondelete="CASCADE"))
    catno: Mapped[str] = mapped_column(Text, server_default="")
    source: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(f"source {_SOURCES}", name="source"),
        Index("ix_release_labels_label_id", "label_id"),
        _schema(),
    )


class _LinkColumns:
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    source_key: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(REAL)
    status: Mapped[str] = mapped_column(Text)
    matched_source: Mapped[str | None] = mapped_column(Text)
    matched_key: Mapped[str | None] = mapped_column(Text)


def _link_args(table: str, entity_column: str) -> tuple[SchemaItem | dict[str, str], ...]:
    return (
        CheckConstraint(f"source {_SOURCES}", name="source"),
        CheckConstraint("status IN ('auto', 'pending', 'confirmed')", name="status"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint(
            "(matched_source IS NULL) = (matched_key IS NULL)"
            " AND (status = 'auto' OR matched_key IS NOT NULL)",
            name="matched",
        ),
        # One entity per source key; suggestions do not count.
        Index(
            f"uq_{table}_source_key",
            "source",
            "source_key",
            unique=True,
            postgresql_where=text("status <> 'pending'"),
        ),
        Index(
            f"uq_{table}_pending",
            "source",
            "source_key",
            "matched_source",
            "matched_key",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index(f"ix_{table}_{entity_column}", entity_column),
        _schema(),
    )


class CatalogArtistLinkRow(_LinkColumns, Base):
    __tablename__ = "artist_links"

    artist_id: Mapped[int] = mapped_column(ForeignKey("catalog.artists.id", ondelete="CASCADE"))

    __table_args__ = _link_args("artist_links", "artist_id")


class CatalogLabelLinkRow(_LinkColumns, Base):
    __tablename__ = "label_links"

    label_id: Mapped[int] = mapped_column(ForeignKey("catalog.labels.id", ondelete="CASCADE"))

    __table_args__ = _link_args("label_links", "label_id")


class CatalogGroupLinkRow(_LinkColumns, Base):
    __tablename__ = "group_links"

    group_id: Mapped[int] = mapped_column(
        ForeignKey("catalog.release_groups.id", ondelete="CASCADE")
    )

    __table_args__ = _link_args("group_links", "group_id")


class CatalogReleaseLinkRow(_LinkColumns, Base):
    __tablename__ = "release_links"

    release_id: Mapped[int] = mapped_column(ForeignKey("catalog.releases.id", ondelete="CASCADE"))

    __table_args__ = _link_args("release_links", "release_id")


class CatalogTrackRow(Base):
    """One recording. What is shown comes from its representative ``(source, source_key)``.

    ``release_source`` and ``release_key`` name its own release, a row of ``track_releases``.
    NULL when no stored release with a title lists it.
    """

    __tablename__ = "tracks"

    id: Mapped[int] = _serial()
    source: Mapped[str] = mapped_column(Text)
    source_key: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    # In credit order.
    artists: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    isrc: Mapped[str | None] = mapped_column(Text)
    # NULL when the source does not say, as Bandcamp never does.
    explicit: Mapped[bool | None] = mapped_column(Boolean)
    # Of the earliest release that lists it.
    year: Mapped[int | None] = mapped_column(SmallInteger)
    release_source: Mapped[str | None] = mapped_column(Text)
    release_key: Mapped[str | None] = mapped_column(Text)
    # Keys of ``track_facets``.
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    label_keys: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    search: Mapped[str] = mapped_column(TSVECTOR)
    added_at: Mapped[datetime] = _added_at()

    __table_args__ = (
        CheckConstraint(f"source {_SHOWN_SOURCES}", name="source"),
        CheckConstraint(f"release_source {_SHOWN_SOURCES}", name="release_source"),
        CheckConstraint("(release_source IS NULL) = (release_key IS NULL)", name="release"),
        CheckConstraint("title <> ''", name="title"),
        Index("ix_tracks_search", "search", postgresql_using="gin"),
        Index("ix_tracks_tags", "tags", postgresql_using="gin"),
        Index("ix_tracks_label_keys", "label_keys", postgresql_using="gin"),
        Index("ix_tracks_year", "year"),
        Index("ix_tracks_duration_ms", "duration_ms"),
        Index("ix_tracks_added_at", "added_at", "id"),
        _schema(),
    )


class CatalogTrackLinkRow(Base):
    """Which recording a source track is. ``origin`` marks the representative."""

    __tablename__ = "track_links"

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    track_id: Mapped[int] = mapped_column(ForeignKey("catalog.tracks.id", ondelete="CASCADE"))
    method: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(f"source {_SHOWN_SOURCES}", name="source"),
        CheckConstraint("method IN ('origin', 'isrc', 'artist_title_duration')", name="method"),
        Index("ix_track_links_track_id", "track_id"),
        _schema(),
    )


class CatalogTrackReleaseRow(Base):
    """One Spotify album or Bandcamp release, as that source describes it.

    ``release_id`` and ``group_id`` point to other tables of the catalog without a foreign key.
    ``is_main`` marks one release per group.
    """

    __tablename__ = "track_releases"

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    release_id: Mapped[int] = mapped_column(BigInteger)
    group_id: Mapped[int] = mapped_column(BigInteger)
    is_main: Mapped[bool] = mapped_column(Boolean)
    title: Mapped[str] = mapped_column(Text)
    artists: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    type: Mapped[str] = mapped_column(Text)
    # As the source writes it: "1999", "1999-05" or a full date.
    released: Mapped[str | None] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(SmallInteger)
    # Both NULL when the release only names its own artist, or "Not On Label".
    label: Mapped[str | None] = mapped_column(Text)
    label_key: Mapped[str | None] = mapped_column(Text)
    cover_url: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    # How many tracks are stored, and how many the source says there are.
    track_count: Mapped[int] = mapped_column(Integer)
    total_tracks: Mapped[int | None] = mapped_column(Integer)
    # NULL when a stored track has no duration.
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    search: Mapped[str] = mapped_column(TSVECTOR)

    __table_args__ = (
        CheckConstraint(f"source {_SHOWN_SOURCES}", name="source"),
        CheckConstraint("title <> ''", name="title"),
        CheckConstraint("type IN ('album', 'ep', 'single', 'compilation', 'unknown')", name="type"),
        CheckConstraint("(label IS NULL) = (label_key IS NULL)", name="label"),
        Index("ix_track_releases_search", "search", postgresql_using="gin"),
        Index("ix_track_releases_group_id", "group_id"),
        Index("ix_track_releases_label_key", "label_key"),
        Index("ix_track_releases_year", "year"),
        _schema(),
    )


class CatalogTrackReleaseItemRow(Base):
    """A track on a release. ``position`` counts from 1 over all discs.

    ``track_key`` is the source track listed. One recording may be on a release twice.
    """

    __tablename__ = "track_release_items"

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    release_key: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    disc_number: Mapped[int] = mapped_column(Integer)
    track_number: Mapped[int] = mapped_column(Integer)
    track_key: Mapped[str] = mapped_column(Text)
    track_id: Mapped[int] = mapped_column(ForeignKey("catalog.tracks.id", ondelete="CASCADE"))

    __table_args__ = (
        CheckConstraint(f"source {_SHOWN_SOURCES}", name="source"),
        Index("ix_track_release_items_track_id", "track_id"),
        _schema(),
    )


class CatalogTrackFacetRow(Base):
    """A tag or label with its usual spelling and the number of recordings that have it."""

    __tablename__ = "track_facets"

    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    tracks: Mapped[int] = mapped_column(Integer)

    __table_args__ = (CheckConstraint("kind IN ('tag', 'label')", name="kind"), _schema())


class CatalogMatchDecisionRow(Base):
    """One decision per pair. The pair is unordered, so it is stored sorted.

    Sorted as Python sorts the two ``SourceKey`` values, which is byte order in UTF-8, hence
    the explicit collation in the check.
    """

    __tablename__ = "match_decisions"

    entity_type: Mapped[str] = mapped_column(Text, primary_key=True)
    left_source: Mapped[str] = mapped_column(Text, primary_key=True)
    left_key: Mapped[str] = mapped_column(Text, primary_key=True)
    right_source: Mapped[str] = mapped_column(Text, primary_key=True)
    right_key: Mapped[str] = mapped_column(Text, primary_key=True)
    decision: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, server_default="")
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('artist', 'label', 'group', 'release')", name="entity_type"
        ),
        CheckConstraint("decision IN ('confirm', 'reject')", name="decision"),
        CheckConstraint(f"left_source {_SOURCES} AND right_source {_SOURCES}", name="sources"),
        CheckConstraint(
            'left_source COLLATE "C" < right_source COLLATE "C" OR ('
            'left_source = right_source AND left_key COLLATE "C" < right_key COLLATE "C")',
            name="ordered",
        ),
        _schema(),
    )


class CatalogChangeRow(Base):
    """A committed transaction wrote something the build reads, and no build has seen it yet.

    Inserted by the trigger function ``catalog.note_change``, deleted by the build that saw it.
    """

    __tablename__ = "changes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    origin: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("origin IN ('spotify', 'discogs', 'bandcamp', 'decisions')", name="origin"),
        _schema(),
    )


class CatalogBuildStateRow(Base):
    """The last successful build. One row, or none before the first; also what a build locks."""

    __tablename__ = "build_state"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    rules_version: Mapped[int] = mapped_column(Integer)
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint("id = 1", name="single"), _schema())
