"""SQLAlchemy mapping of the Discogs catalog, in the ``discogs`` schema.

Primary keys are Discogs' own integer ids (no autoincrement). The tables share the declarative
``Base`` of the Spotify models, so Alembic and the test fixtures see one metadata; only the
schema differs, and foreign keys spell it out.

Stubs: an artist, label, master or release first seen as a reference has ``is_stub = true``
and ``fetched_at IS NULL``; a full fetch flips both. A CHECK keeps the two in step, so every
fetched entity has ``fetched_at``.

Resuming a walk: ``sync_state`` records the next listing page per target, and
``release_listings`` links each target to the releases its listing showed. A listed release
that was never fetched is a stub row, so "what is still to fetch" is a plain join
(``unfetched_release_ids``) and survives an interruption between listing and fetching.

Child rows (credits, labels, formats, identifiers, tracks) are keyed by their position in the
release, never by the entity they reference: a release can credit one artist twice or carry
one label with two catalogue numbers. Reference columns are nullable because Discogs uses id 0
or omits the id for some credits; the name is kept either way.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from uyecat.domain.discogs import (
    DiscogsEntityType,
)
from uyecat.domain.models import (
    TaskEntityRole,
)
from uyemanager.infra.db.models import (
    Base,
    SourceTaskEntityMixin,
    one_of,
)

DISCOGS_SCHEMA = "discogs"

_STUB_CHECK = "is_stub OR fetched_at IS NOT NULL"


def _schema() -> dict[str, str]:
    return {"schema": DISCOGS_SCHEMA}


def _discogs_id() -> Mapped[int]:
    return mapped_column(BigInteger, primary_key=True, autoincrement=False)


def _stub_flag() -> Mapped[bool]:
    return mapped_column(Boolean, server_default=text("true"))


def _fetched_at() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True))


def _release_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("discogs.releases.id", ondelete="CASCADE"), primary_key=True)


class DiscogsArtistRow(Base):
    __tablename__ = "artists"

    id: Mapped[int] = _discogs_id()
    name: Mapped[str] = mapped_column(Text, server_default="")
    real_name: Mapped[str] = mapped_column(Text, server_default="")
    profile: Mapped[str] = mapped_column(Text, server_default="")
    data_quality: Mapped[str] = mapped_column(Text, server_default="")
    is_stub: Mapped[bool] = _stub_flag()
    fetched_at: Mapped[datetime | None] = _fetched_at()

    __table_args__ = (CheckConstraint(_STUB_CHECK, name="fetched"), _schema())


class DiscogsLabelRow(Base):
    __tablename__ = "labels"

    id: Mapped[int] = _discogs_id()
    name: Mapped[str] = mapped_column(Text, server_default="")
    profile: Mapped[str] = mapped_column(Text, server_default="")
    contact_info: Mapped[str] = mapped_column(Text, server_default="")
    data_quality: Mapped[str] = mapped_column(Text, server_default="")
    parent_label_id: Mapped[int | None] = mapped_column(
        ForeignKey("discogs.labels.id", ondelete="SET NULL")
    )
    is_stub: Mapped[bool] = _stub_flag()
    fetched_at: Mapped[datetime | None] = _fetched_at()

    __table_args__ = (
        CheckConstraint(_STUB_CHECK, name="fetched"),
        Index("ix_labels_parent_label_id", "parent_label_id"),
        _schema(),
    )


class DiscogsMasterRow(Base):
    __tablename__ = "masters"

    id: Mapped[int] = _discogs_id()
    title: Mapped[str] = mapped_column(Text, server_default="")
    year: Mapped[int | None] = mapped_column(SmallInteger)
    # No FK: the main release is usually not fetched yet when its master is.
    main_release_id: Mapped[int | None] = mapped_column(BigInteger)
    data_quality: Mapped[str] = mapped_column(Text, server_default="")
    is_stub: Mapped[bool] = _stub_flag()
    fetched_at: Mapped[datetime | None] = _fetched_at()
    # Progress of `/masters/{id}/versions`, independent of whether the master itself was
    # fetched: a listing only ever stubs it, and its editions are what is wanted.
    versions_next_page: Mapped[int] = mapped_column(Integer, server_default="1")
    versions_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Discogs answered 404 (deleted or merged); not asked again until `--force`.
    gone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint(_STUB_CHECK, name="fetched"), _schema())


class DiscogsReleaseRow(Base):
    __tablename__ = "releases"

    id: Mapped[int] = _discogs_id()
    master_id: Mapped[int | None] = mapped_column(
        ForeignKey("discogs.masters.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(Text, server_default="")
    country: Mapped[str] = mapped_column(Text, server_default="")
    # Raw text as Discogs gives it: "1999", "1999-05", "1999-05-17" or empty.
    released: Mapped[str] = mapped_column(Text, server_default="")
    year: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(Text, server_default="")
    data_quality: Mapped[str] = mapped_column(Text, server_default="")
    is_stub: Mapped[bool] = _stub_flag()
    fetched_at: Mapped[datetime | None] = _fetched_at()
    # Discogs answered 404 (deleted or merged); not asked again until `--force`.
    gone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_STUB_CHECK, name="fetched"),
        Index("ix_releases_master_id", "master_id"),
        _schema(),
    )


class DiscogsReleaseArtistRow(Base):
    __tablename__ = "release_artists"

    release_id: Mapped[int] = _release_fk()
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    artist_id: Mapped[int | None] = mapped_column(
        ForeignKey("discogs.artists.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(Text)
    anv: Mapped[str] = mapped_column(Text, server_default="")
    join: Mapped[str] = mapped_column(Text, server_default="")
    role: Mapped[str] = mapped_column(Text, server_default="")
    tracks: Mapped[str] = mapped_column(Text, server_default="")
    is_extra: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    __table_args__ = (Index("ix_release_artists_artist_id", "artist_id"), _schema())


class DiscogsReleaseLabelRow(Base):
    __tablename__ = "release_labels"

    release_id: Mapped[int] = _release_fk()
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    label_id: Mapped[int | None] = mapped_column(
        ForeignKey("discogs.labels.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(Text)
    catno: Mapped[str] = mapped_column(Text, server_default="")

    __table_args__ = (Index("ix_release_labels_label_id", "label_id"), _schema())


class DiscogsReleaseFormatRow(Base):
    __tablename__ = "release_formats"

    release_id: Mapped[int] = _release_fk()
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text)
    qty: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, server_default="")
    descriptions: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")

    __table_args__ = (_schema(),)


class DiscogsReleaseIdentifierRow(Base):
    __tablename__ = "release_identifiers"

    release_id: Mapped[int] = _release_fk()
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    type: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text, server_default="")
    description: Mapped[str] = mapped_column(Text, server_default="")
    # Digits only, leading zeros stripped; NULL unless this is a barcode of plausible length.
    barcode_normalized: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index(
            "ix_release_identifiers_barcode_normalized",
            "barcode_normalized",
            postgresql_where=text("barcode_normalized IS NOT NULL"),
        ),
        _schema(),
    )


class DiscogsReleaseTrackRow(Base):
    __tablename__ = "release_tracks"

    release_id: Mapped[int] = _release_fk()
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    position: Mapped[str] = mapped_column(Text, server_default="")
    type: Mapped[str] = mapped_column(Text, server_default="track")
    title: Mapped[str] = mapped_column(Text, server_default="")
    duration: Mapped[str] = mapped_column(Text, server_default="")
    duration_seconds: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (_schema(),)


class DiscogsRawPayloadRow(Base):
    """Verbatim response per ``(entity_type, entity_id, endpoint)``; the newest one wins."""

    __tablename__ = "raw_payloads"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[int] = mapped_column(BigInteger)
    endpoint: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "endpoint", name="uq_raw_payloads_entity"),
        CheckConstraint(
            "entity_type IN ('artist', 'label', 'master', 'release')", name="entity_type"
        ),
        _schema(),
    )


class DiscogsSyncStateRow(Base):
    __tablename__ = "sync_state"

    target_type: Mapped[str] = mapped_column(Text, primary_key=True)
    target_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    next_page: Mapped[int] = mapped_column(Integer, server_default="1")
    total_pages: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Set by `--force`: releases fetched before this moment are due again.
    refetch_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("target_type IN ('artist', 'label')", name="target_type"),
        _schema(),
    )


class DiscogsReleaseListingRow(Base):
    """Which releases a target's listing showed. Accumulates; never rewritten."""

    __tablename__ = "release_listings"

    target_type: Mapped[str] = mapped_column(Text, primary_key=True)
    target_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    release_id: Mapped[int] = mapped_column(
        ForeignKey("discogs.releases.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, server_default="")

    __table_args__ = (
        CheckConstraint("target_type IN ('artist', 'label')", name="target_type"),
        Index("ix_release_listings_release_id", "release_id"),
        _schema(),
    )


class DiscogsMasterListingRow(Base):
    """Which masters a target's listing showed. Accumulates; never rewritten."""

    __tablename__ = "master_listings"

    target_type: Mapped[str] = mapped_column(Text, primary_key=True)
    target_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    master_id: Mapped[int] = mapped_column(
        ForeignKey("discogs.masters.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, server_default="")

    __table_args__ = (
        CheckConstraint("target_type IN ('artist', 'label')", name="target_type"),
        Index("ix_master_listings_master_id", "master_id"),
        _schema(),
    )


class DiscogsTaskEntityRow(SourceTaskEntityMixin, Base):
    """Which task saw which entity. Accumulates; only deleting the task removes rows."""

    __tablename__ = "task_entities"

    __table_args__ = (
        CheckConstraint(one_of("entity_type", DiscogsEntityType), name="entity_type"),
        CheckConstraint(one_of("role", TaskEntityRole), name="role"),
        Index("ix_task_entities_entity_type_entity_id", "entity_type", "entity_id"),
        _schema(),
    )
