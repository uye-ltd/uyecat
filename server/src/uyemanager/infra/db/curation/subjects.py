"""Whether what a job is about is hidden: its subjects read as the records they name."""

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.domain.bandcamp import (
    host_of,
)
from uyecat.domain.labels import (
    normalize_label,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyecat.domain.normalization import (
    normalize_artist,
)
from uyemanager.domain.catalog import (
    CatalogSource,
)
from uyemanager.domain.curation import (
    CurationKind,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampAccountRow,
)
from uyemanager.infra.db.curation.links import (
    hidden_keys,
)
from uyemanager.jobs.models import (
    Goal,
    Subject,
)

# The kinds the subject of a goal may be hidden as. An account is a label or an artist.
_SUBJECTS: dict[Goal, tuple[CurationKind, ...]] = {
    Goal.artist_releases: (CurationKind.artist,),
    Goal.artist_appearances: (CurationKind.artist,),
    Goal.label_releases: (CurationKind.label,),
    Goal.bandcamp_account: (CurationKind.label, CurationKind.artist),
}


class SqlHiddenSubjects:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def sources(
        self, goal: Goal, subjects: Mapping[TaskSource, Subject]
    ) -> frozenset[TaskSource]:
        found = set()
        for kind in _SUBJECTS.get(goal, ()):
            for source, subject in subjects.items():
                keys = await self._keys(goal, kind, source, subject)
                if keys and await self._any_hidden(kind, source, keys):
                    found.add(source)
        return frozenset(found)

    async def _any_hidden(self, kind: CurationKind, source: TaskSource, keys: list[str]) -> bool:
        hidden = hidden_keys(kind, CatalogSource(source.value)).subquery()
        statement = select(hidden.c.source_key).where(hidden.c.source_key.in_(keys)).limit(1)
        return await self._session.scalar(statement) is not None

    async def _keys(
        self, goal: Goal, kind: CurationKind, source: TaskSource, subject: Subject
    ) -> list[str]:
        """Write a subject as the source keys it stands for (``domain/catalog.py``)."""
        if source is TaskSource.discogs:
            return [subject.key]
        if source is TaskSource.spotify:
            # Spotify has no labels: the subject is the text of one.
            return [normalize_label(subject.key) if kind is CurationKind.label else subject.key]
        # The subject is the address of the confirmed account; artists and labels of others are
        # found on its pages by name.
        account = await self._session.scalar(
            select(BandcampAccountRow.id).where(BandcampAccountRow.host == host_of(subject.key))
        )
        keys = [f"account:{account}"] if kind is CurationKind.label and account else []
        if goal is Goal.label_releases:
            keys.append(f"name:{normalize_label(subject.name)}")
        elif kind is CurationKind.artist and account:
            keys.append(f"{account}:{normalize_artist(subject.name)}")
        return keys
