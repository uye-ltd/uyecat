"""SQLAlchemy mapping of the unified catalog, in the ``catalog`` schema.

Two kinds of tables live here:

- **Rebuilt** by every ``catalog build``: everything except ``match_decisions``. They are
  emptied and refilled in one transaction. Ids survive a rebuild (``app/catalog_content.py``
  says how), but a merge retires one, so keep a source key when a lasting reference is needed.
- **Kept**: ``match_decisions``, the user's word on pairs of source entities. It names source
  keys, never catalog ids, has no foreign key to the rebuilt tables, and a build only reads it.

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
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import SchemaItem

from spotify_scraper.infra.db.models import Base

CATALOG_SCHEMA = "catalog"

_SOURCES = "IN ('spotify', 'discogs', 'bandcamp')"


def _schema() -> dict[str, str]:
    return {"schema": CATALOG_SCHEMA}


def _serial() -> Mapped[int]:
    return mapped_column(BigInteger, primary_key=True, autoincrement=True)


class CatalogArtistRow(Base):
    __tablename__ = "artists"

    id: Mapped[int] = _serial()
    name: Mapped[str] = mapped_column(Text)

    __table_args__ = (CheckConstraint("name <> ''", name="name"), _schema())


class CatalogLabelRow(Base):
    __tablename__ = "labels"

    id: Mapped[int] = _serial()
    name: Mapped[str] = mapped_column(Text)

    __table_args__ = (CheckConstraint("name <> ''", name="name"), _schema())


class CatalogGroupRow(Base):
    """An album as a work, whatever the number of its editions."""

    __tablename__ = "release_groups"

    id: Mapped[int] = _serial()
    title: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    # The earliest year known to any source.
    year: Mapped[int | None] = mapped_column(SmallInteger)

    __table_args__ = (
        CheckConstraint("title <> ''", name="title"),
        CheckConstraint("type IN ('album', 'ep', 'single', 'compilation', 'unknown')", name="type"),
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

    __table_args__ = (
        CheckConstraint("title <> ''", name="title"),
        Index("ix_releases_group_id", "group_id"),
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
