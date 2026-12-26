"""Looking through the collection. Reads only; every method sees one state of the database."""

from collections.abc import Sequence

from uyemanager.domain.browse import (
    Collaborator,
    EntryDetail,
    EntryFilter,
    EntryItem,
    EntryNotFoundError,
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
    completeness,
)
from uyemanager.domain.browse_ports import (
    BrowseUnitOfWorkFactory,
)
from uyemanager.domain.catalog import (
    CatalogKind,
)
from uyemanager.domain.curation import (
    OwnFilter,
)
from uyemanager.domain.source_keys import (
    format_source_key,
    parse_source_key,
    spellings,
)


class BrowseCatalogUseCase:
    """Artists, labels, releases and tracks of the catalog."""

    def __init__(self, uow_factory: BrowseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def entries(
        self,
        kind: CatalogKind,
        where: EntryFilter,
        sort: EntrySort,
        *,
        cursor: str | None,
        limit: int,
    ) -> Page[EntryItem]:
        async with self._uow_factory() as uow:
            return await uow.collection.entries(kind, where, sort, cursor, limit)

    async def entry(self, kind: CatalogKind, entry_id: int) -> EntryDetail:
        """Describe one artist or label, and how much of it each source has given."""
        async with self._uow_factory() as uow:
            facts = await uow.collection.entry(kind, entry_id)
        if facts is None:
            raise _missing(kind.value, entry_id)
        return EntryDetail(facts, completeness(facts.walks))

    async def collaborators(
        self, artist_id: int, *, cursor: str | None, limit: int
    ) -> Page[Collaborator]:
        async with self._uow_factory() as uow:
            if not await uow.collection.exists(CatalogKind.artist, artist_id):
                raise _missing("artist", artist_id)
            return await uow.collection.collaborators(artist_id, cursor, limit)

    async def label_artists(
        self, label_id: int, *, cursor: str | None, limit: int
    ) -> Page[LabelArtist]:
        async with self._uow_factory() as uow:
            if not await uow.collection.exists(CatalogKind.label, label_id):
                raise _missing("label", label_id)
            return await uow.collection.label_artists(label_id, cursor, limit)

    async def releases(
        self, where: ReleaseFilter, sort: ReleaseSort, *, cursor: str | None, limit: int
    ) -> Page[ReleaseItem]:
        async with self._uow_factory() as uow:
            return await uow.collection.releases(where, sort, cursor, limit)

    async def release(self, group_id: int) -> ReleaseDetail:
        async with self._uow_factory() as uow:
            found = await uow.collection.release(group_id)
        if found is None:
            raise _missing("release", group_id)
        return found

    async def side(self, kind: CatalogKind, key: str) -> MatchSide:
        """Describe one side of a suggestion, given as ``source:key``.

        Raises:
            InvalidSourceKeyError: the key is malformed.
            EntryNotFoundError: the catalog has no entry with that record.
        """
        parsed = parse_source_key(kind, key)
        async with self._uow_factory() as uow:
            for spelled in spellings(kind, parsed):
                if found := await uow.collection.side(kind, spelled):
                    return found
        raise EntryNotFoundError(f"no {kind.value} {key!r} in the catalog")

    async def tracks(
        self,
        query: str | None,
        own: OwnFilter | None = None,
        *,
        cursor: str | None,
        limit: int,
    ) -> Page[TrackItem]:
        async with self._uow_factory() as uow:
            return await uow.collection.tracks(query, own or OwnFilter(), cursor, limit)

    async def track(self, track_id: int) -> TrackDetail:
        async with self._uow_factory() as uow:
            found = await uow.collection.track(track_id)
        if found is None:
            raise _missing("track", track_id)
        return found

    async def search(self, query: str, *, limit: int) -> SearchResults:
        async with self._uow_factory() as uow:
            return await uow.collection.search(query, limit)

    async def lookup(self, kind: CatalogKind, text: str) -> int:
        """Return the id of the entry a source record belongs to, by ``source:key``.

        Raises:
            InvalidSourceKeyError: the key is malformed.
            EntryNotFoundError: the catalog has no such record.
        """
        key = parse_source_key(kind, text)
        async with self._uow_factory() as uow:
            for spelling in spellings(kind, key):
                found = await uow.collection.lookup(kind, spelling)
                if found is not None:
                    return found
        raise EntryNotFoundError(f"the catalog has no {kind.value} {format_source_key(key)!r}")

    async def raw(self, kind: CatalogKind, text: str) -> Sequence[RawRecord]:
        """Return the stored responses of a source record.

        Raises:
            InvalidSourceKeyError: the key is malformed.
            EntryNotFoundError: nothing is stored for it.
        """
        key = parse_source_key(kind, text)
        async with self._uow_factory() as uow:
            for spelling in spellings(kind, key):
                if found := await uow.records.raw(kind, spelling):
                    return found
        raise EntryNotFoundError(f"no stored response of {kind.value} {format_source_key(key)!r}")

    async def statistics(self) -> Statistics:
        async with self._uow_factory() as uow:
            return await uow.statistics.statistics()


class BrowseLibraryUseCase:
    """The user's Spotify library. *past* reads what was there earlier and is not now."""

    def __init__(self, uow_factory: BrowseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def summary(self) -> LibrarySummary:
        async with self._uow_factory() as uow:
            return await uow.library.summary()

    async def followed(
        self, *, past: bool = False, cursor: str | None, limit: int
    ) -> Page[FollowedArtist]:
        async with self._uow_factory() as uow:
            return await uow.library.followed(past, cursor, limit)

    async def albums(
        self, *, past: bool = False, cursor: str | None, limit: int
    ) -> Page[SavedAlbum]:
        async with self._uow_factory() as uow:
            return await uow.library.albums(past, cursor, limit)

    async def tracks(
        self, *, past: bool = False, cursor: str | None, limit: int
    ) -> Page[LibraryTrack]:
        async with self._uow_factory() as uow:
            return await uow.library.tracks(past, cursor, limit)

    async def playlists(
        self, *, past: bool = False, cursor: str | None, limit: int
    ) -> Page[Playlist]:
        async with self._uow_factory() as uow:
            return await uow.library.playlists(past, cursor, limit)

    async def playlist(self, spotify_id: str) -> Playlist:
        async with self._uow_factory() as uow:
            found = await uow.library.playlist(spotify_id)
        if found is None:
            raise _missing("playlist", spotify_id)
        return found

    async def playlist_tracks(
        self, spotify_id: str, *, cursor: str | None, limit: int
    ) -> Page[LibraryTrack]:
        async with self._uow_factory() as uow:
            if await uow.library.playlist(spotify_id) is None:
                raise _missing("playlist", spotify_id)
            return await uow.library.playlist_tracks(spotify_id, cursor, limit)


def _missing(kind: str, entry_id: object) -> EntryNotFoundError:
    return EntryNotFoundError(f"there is no {kind} {entry_id}")
