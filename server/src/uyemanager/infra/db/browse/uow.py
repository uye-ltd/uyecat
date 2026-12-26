"""One read-only transaction: everything a request reads is of one moment."""

from collections.abc import Sequence
from typing import Self

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from uyemanager.domain.browse import (
    Collaborator,
    EntryFacts,
    EntryFilter,
    EntryItem,
    EntrySort,
    FollowedArtist,
    LabelArtist,
    LibrarySummary,
    LibraryTrack,
    MatchSide,
    Page,
    Playlist,
    RawRecord,
    ReleaseDetail,
    ReleaseFilter,
    ReleaseItem,
    ReleaseSort,
    SavedAlbum,
    SearchResults,
    Statistics,
    TrackDetail,
    TrackItem,
)
from uyemanager.domain.browse_ports import (
    CollectionReader,
    LibraryReader,
    RecordReader,
    StatisticsReader,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    SourceKey,
)
from uyemanager.domain.curation import (
    OwnFilter,
)
from uyemanager.infra.db.browse import (
    details,
    library,
    lists,
    records,
    search,
    side,
    statistics,
)
from uyemanager.infra.db.browse.common import (
    ENTRIES,
)
from uyemanager.infra.db.uow_base import (
    SqlUnitOfWorkBase,
)


class SqlCollectionReader:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def entries(
        self,
        kind: CatalogKind,
        where: EntryFilter,
        sort: EntrySort,
        cursor: str | None,
        limit: int,
    ) -> Page[EntryItem]:
        return await lists.entries(self._session, kind, where, sort, cursor=cursor, limit=limit)

    async def entry(self, kind: CatalogKind, entry_id: int) -> EntryFacts | None:
        return await details.entry(self._session, kind, entry_id)

    async def exists(self, kind: CatalogKind, entry_id: int) -> bool:
        row = ENTRIES[kind]
        found = await self._session.get(row, entry_id)
        return found is not None

    async def collaborators(
        self, artist_id: int, cursor: str | None, limit: int
    ) -> Page[Collaborator]:
        return await lists.collaborators(self._session, artist_id, cursor, limit)

    async def label_artists(
        self, label_id: int, cursor: str | None, limit: int
    ) -> Page[LabelArtist]:
        return await lists.label_artists(self._session, label_id, cursor, limit)

    async def releases(
        self, where: ReleaseFilter, sort: ReleaseSort, cursor: str | None, limit: int
    ) -> Page[ReleaseItem]:
        return await lists.releases(self._session, where, sort, cursor, limit)

    async def release(self, group_id: int) -> ReleaseDetail | None:
        return await details.release(self._session, group_id)

    async def tracks(
        self, query: str | None, own: OwnFilter, cursor: str | None, limit: int
    ) -> Page[TrackItem]:
        return await lists.tracks(self._session, query, own, cursor, limit)

    async def track(self, track_id: int) -> TrackDetail | None:
        return await details.track(self._session, track_id)

    async def search(self, query: str, limit: int) -> SearchResults:
        return await search.search(self._session, query, limit)

    async def side(self, kind: CatalogKind, key: SourceKey) -> MatchSide | None:
        return await side.side(self._session, kind, key)

    async def lookup(self, kind: CatalogKind, key: SourceKey) -> int | None:
        return await search.lookup(self._session, kind, key)


class SqlLibraryReader:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def summary(self) -> LibrarySummary:
        return await library.summary(self._session)

    async def followed(self, past: bool, cursor: str | None, limit: int) -> Page[FollowedArtist]:
        return await library.followed(self._session, past, cursor, limit)

    async def albums(self, past: bool, cursor: str | None, limit: int) -> Page[SavedAlbum]:
        return await library.albums(self._session, past, cursor, limit)

    async def tracks(self, past: bool, cursor: str | None, limit: int) -> Page[LibraryTrack]:
        return await library.tracks(self._session, past, cursor, limit)

    async def playlists(self, past: bool, cursor: str | None, limit: int) -> Page[Playlist]:
        return await library.playlists(self._session, past, cursor, limit)

    async def playlist(self, spotify_id: str) -> Playlist | None:
        return await library.playlist(self._session, spotify_id)

    async def playlist_tracks(
        self, spotify_id: str, cursor: str | None, limit: int
    ) -> Page[LibraryTrack]:
        return await library.playlist_tracks(self._session, spotify_id, cursor, limit)


class SqlRecordReader:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def raw(self, kind: CatalogKind, key: SourceKey) -> Sequence[RawRecord]:
        return await records.raw(self._session, kind, key)


class SqlStatisticsReader:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def statistics(self) -> Statistics:
        return await statistics.statistics(self._session)


class SqlAlchemyBrowseUnitOfWork(SqlUnitOfWorkBase):
    """Nothing is committed: there is nothing to write."""

    collection: CollectionReader
    library: LibraryReader
    records: RecordReader
    statistics: StatisticsReader

    def _open(self, session: AsyncSession) -> None:
        self.collection = SqlCollectionReader(session)
        self.library = SqlLibraryReader(session)
        self.records = SqlRecordReader(session)
        self.statistics = SqlStatisticsReader(session)

    async def __aenter__(self) -> Self:
        await super().__aenter__()
        assert self._session is not None
        await self._session.connection(
            execution_options={
                "isolation_level": "REPEATABLE READ",
                "postgresql_readonly": True,
            }
        )
        # Compiling a query costs more than these save by it.
        await self._session.execute(text("SET LOCAL jit = off"))
        return self
