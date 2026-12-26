"""Ports of what the interface reads. One unit of work sees one state of the database."""

from collections.abc import Callable, Sequence
from types import TracebackType
from typing import Protocol, Self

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
from uyemanager.domain.catalog import (
    CatalogKind,
    SourceKey,
)
from uyemanager.domain.curation import (
    OwnFilter,
)


class CollectionReader(Protocol):
    """The catalog. ``kind`` of an entry is artist or label.

    A list takes the cursor of the page before and raises ``InvalidCursorError`` for one that
    is not of this list and order. A single thing that is not there is ``None``.
    """

    async def entries(
        self,
        kind: CatalogKind,
        where: EntryFilter,
        sort: EntrySort,
        cursor: str | None,
        limit: int,
    ) -> Page[EntryItem]: ...

    async def entry(self, kind: CatalogKind, entry_id: int) -> EntryFacts | None: ...

    async def exists(self, kind: CatalogKind, entry_id: int) -> bool: ...

    async def collaborators(
        self, artist_id: int, cursor: str | None, limit: int
    ) -> Page[Collaborator]: ...

    async def label_artists(
        self, label_id: int, cursor: str | None, limit: int
    ) -> Page[LabelArtist]: ...

    async def releases(
        self, where: ReleaseFilter, sort: ReleaseSort, cursor: str | None, limit: int
    ) -> Page[ReleaseItem]: ...

    async def release(self, group_id: int) -> ReleaseDetail | None: ...

    async def tracks(
        self, query: str | None, own: OwnFilter, cursor: str | None, limit: int
    ) -> Page[TrackItem]: ...

    async def track(self, track_id: int) -> TrackDetail | None: ...

    async def search(self, query: str, limit: int) -> SearchResults: ...

    async def side(self, kind: CatalogKind, key: SourceKey) -> MatchSide | None:
        """Describe the entry of a source record for the review of a suggestion."""
        ...

    async def lookup(self, kind: CatalogKind, key: SourceKey) -> int | None:
        """Return the id the entry of a source record has now."""
        ...


class LibraryReader(Protocol):
    """The user's Spotify library as it was collected."""

    async def summary(self) -> LibrarySummary: ...

    async def followed(
        self, past: bool, cursor: str | None, limit: int
    ) -> Page[FollowedArtist]: ...

    async def albums(self, past: bool, cursor: str | None, limit: int) -> Page[SavedAlbum]: ...

    async def tracks(self, past: bool, cursor: str | None, limit: int) -> Page[LibraryTrack]: ...

    async def playlists(self, past: bool, cursor: str | None, limit: int) -> Page[Playlist]: ...

    async def playlist(self, spotify_id: str) -> Playlist | None: ...

    async def playlist_tracks(
        self, spotify_id: str, cursor: str | None, limit: int
    ) -> Page[LibraryTrack]: ...


class RecordReader(Protocol):
    """The stored responses of one source record."""

    async def raw(self, kind: CatalogKind, key: SourceKey) -> Sequence[RawRecord]: ...


class StatisticsReader(Protocol):
    async def statistics(self) -> Statistics: ...


class BrowseUnitOfWork(Protocol):
    """A read-only look at one state of the database. It takes no lock a writer waits for."""

    @property
    def collection(self) -> CollectionReader: ...

    @property
    def library(self) -> LibraryReader: ...

    @property
    def records(self) -> RecordReader: ...

    @property
    def statistics(self) -> StatisticsReader: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


BrowseUnitOfWorkFactory = Callable[[], BrowseUnitOfWork]
