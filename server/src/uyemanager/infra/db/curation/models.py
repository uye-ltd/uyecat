"""SQLAlchemy mapping of the user's own data, in the ``curation`` schema.

Rows name source records, never catalog ids (``domain/curation.py``). ``db reset`` carries both
tables across.
"""

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Text, false, func
from sqlalchemy.orm import Mapped, mapped_column

from uyemanager.infra.db.models import (
    Base,
)

CURATION_SCHEMA = "curation"

_KINDS = "kind IN ('artist', 'label', 'group', 'track')"
_SOURCES = "source IN ('spotify', 'discogs', 'bandcamp')"


class CurationMarkRow(Base):
    """A row that says nothing is deleted."""

    __tablename__ = "marks"

    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    favourite: Mapped[bool] = mapped_column(Boolean, server_default=false())
    hidden: Mapped[bool] = mapped_column(Boolean, server_default=false())
    note: Mapped[str] = mapped_column(Text, server_default="")
    noted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_KINDS, name="kind"),
        CheckConstraint(_SOURCES, name="source"),
        {"schema": CURATION_SCHEMA},
    )


class CurationTagRow(Base):
    """``tag_key`` is what tags are compared by, ``tag`` how the user wrote it."""

    __tablename__ = "tags"

    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    tag_key: Mapped[str] = mapped_column(Text, primary_key=True)
    tag: Mapped[str] = mapped_column(Text)
    tagged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(_KINDS, name="kind"),
        CheckConstraint(_SOURCES, name="source"),
        Index("ix_tags_tag_key", "tag_key", "kind"),
        {"schema": CURATION_SCHEMA},
    )
