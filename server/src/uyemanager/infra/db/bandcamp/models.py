"""SQLAlchemy mapping of the Bandcamp catalog, in the ``bandcamp`` schema.

Primary keys are Bandcamp's own numeric ids (no autoincrement). **Albums and tracks are
separate id spaces**, so a release is keyed by ``(item_type, id)`` and every child points at
that pair; an ``id`` alone would merge album 5 with track 5.

The seller (``releases.account_id``) and the artist (``releases.artist``, free text) are
separate columns: on a label's account they are different people.

Stubs work as in the Discogs schema: a row first seen as a reference has ``is_stub = true`` and
``fetched_at IS NULL``, a CHECK keeps the two in step, a stub never overwrites a fetched row.
``releases.gone_at`` marks a release the source no longer has, so it is not asked again until
``--force``.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from uyecat.domain.bandcamp import (
    BandcampEntityType,
)
from uyecat.domain.models import (
    TaskEntityRole,
)
from uyemanager.infra.db.models import (
    Base,
    SourceTaskEntityMixin,
    one_of,
)

BANDCAMP_SCHEMA = "bandcamp"

_STUB_CHECK = "is_stub OR fetched_at IS NOT NULL"
_ITEM_TYPES = "item_type IN ('album', 'track')"


def _schema() -> dict[str, str]:
    return {"schema": BANDCAMP_SCHEMA}


def _release_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["item_type", "release_id"],
        ["bandcamp.releases.item_type", "bandcamp.releases.id"],
        ondelete="CASCADE",
    )


class BandcampAccountRow(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    is_label: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    host: Mapped[str] = mapped_column(Text, server_default="")
    name: Mapped[str] = mapped_column(Text, server_default="")
    location: Mapped[str] = mapped_column(Text, server_default="")
    is_stub: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_STUB_CHECK, name="fetched"),
        Index("ix_accounts_host", "host"),
        _schema(),
    )


class BandcampReleaseRow(Base):
    __tablename__ = "releases"

    item_type: Mapped[str] = mapped_column(Text, primary_key=True)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    # The seller: the account the release is sold from, not necessarily its artist.
    account_id: Mapped[int] = mapped_column(ForeignKey("bandcamp.accounts.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text, server_default="")
    artist: Mapped[str] = mapped_column(Text, server_default="")
    release_date: Mapped[date | None] = mapped_column(Date)
    # As given; `upc_normalized` is digits with leading zeros stripped, for comparison.
    upc: Mapped[str] = mapped_column(Text, server_default="")
    upc_normalized: Mapped[str | None] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text, server_default="")
    art_id: Mapped[int | None] = mapped_column(BigInteger)
    url: Mapped[str] = mapped_column(Text, server_default="")
    is_stub: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_feature: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    __table_args__ = (
        CheckConstraint(_STUB_CHECK, name="fetched"),
        CheckConstraint(_ITEM_TYPES, name="item_type"),
        Index("ix_releases_account_id", "account_id"),
        Index(
            "ix_releases_upc_normalized",
            "upc_normalized",
            postgresql_where=text("upc_normalized IS NOT NULL"),
        ),
        _schema(),
    )


class BandcampTrackRow(Base):
    """A track of a release, keyed by its place in the list.

    ``track_id`` is in the track id space and may be missing; it is not unique, because the
    same track can appear on several releases.
    """

    __tablename__ = "tracks"

    item_type: Mapped[str] = mapped_column(Text, primary_key=True)
    release_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    track_id: Mapped[int | None] = mapped_column(BigInteger)
    number: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text, server_default="")
    artist: Mapped[str] = mapped_column(Text, server_default="")
    isrc: Mapped[str] = mapped_column(Text, server_default="")
    duration_seconds: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        _release_fk(),
        Index("ix_tracks_track_id", "track_id"),
        Index("ix_tracks_isrc", "isrc", postgresql_where=text("isrc <> ''")),
        _schema(),
    )


class BandcampReleaseTagRow(Base):
    __tablename__ = "release_tags"

    item_type: Mapped[str] = mapped_column(Text, primary_key=True)
    release_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    tag: Mapped[str] = mapped_column(Text)

    __table_args__ = (_release_fk(), Index("ix_release_tags_tag", "tag"), _schema())


class BandcampListingRow(Base):
    """Which releases an account's listing showed. Accumulates; never rewritten."""

    __tablename__ = "account_listings"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("bandcamp.accounts.id", ondelete="CASCADE"), primary_key=True
    )
    item_type: Mapped[str] = mapped_column(Text, primary_key=True)
    release_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["item_type", "release_id"],
            ["bandcamp.releases.item_type", "bandcamp.releases.id"],
            ondelete="CASCADE",
        ),
        Index("ix_account_listings_release", "item_type", "release_id"),
        _schema(),
    )


class BandcampRawPayloadRow(Base):
    """The newest verbatim document per ``(entity_type, entity_id)``."""

    __tablename__ = "raw_payloads"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[int] = mapped_column(BigInteger)
    url: Mapped[str] = mapped_column(Text, server_default="")
    content_type: Mapped[str] = mapped_column(Text, server_default="")
    body: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", name="uq_raw_payloads_entity"),
        CheckConstraint("entity_type IN ('account', 'album', 'track')", name="entity_type"),
        _schema(),
    )


class BandcampSyncStateRow(Base):
    __tablename__ = "sync_state"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("bandcamp.accounts.id", ondelete="CASCADE"), primary_key=True
    )
    next_page: Mapped[int] = mapped_column(Integer, server_default="1")
    total_pages: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Set by `--force`: releases fetched before this moment are due again.
    refetch_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (_schema(),)


class BandcampTaskEntityRow(SourceTaskEntityMixin, Base):
    """Which task saw which entity. Accumulates; only deleting the task removes rows."""

    __tablename__ = "task_entities"

    __table_args__ = (
        CheckConstraint(one_of("entity_type", BandcampEntityType), name="entity_type"),
        CheckConstraint(one_of("role", TaskEntityRole), name="role"),
        Index("ix_task_entities_entity_type_entity_id", "entity_type", "entity_id"),
        _schema(),
    )
