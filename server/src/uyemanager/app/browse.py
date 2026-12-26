"""Looking through the collection. Reads only; every method sees one state of the database."""

from collections.abc import Sequence

from uyemanager.domain.browse import (
    Collaborator,
    CollectionState,
    Completeness,
    EntryDetail,
    EntryFacts,
    EntryFilter,
    EntryItem,
    EntryNotFoundError,
    EntrySort,
    FollowedArtist,
    LabelArtist,
    LibrarySummary,
    LibraryTrack,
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
    WalkFacts,
)
from uyemanager.domain.browse_ports import (
    BrowseUnitOfWorkFactory,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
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
        return EntryDetail(facts, completeness(facts))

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

    async def tracks(self, query: str | None, *, cursor: str | None, limit: int) -> Page[TrackItem]:
        async with self._uow_factory() as uow:
            return await uow.collection.tracks(query, cursor, limit)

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
    """The user's Spotify library, and what of it is collected."""

    def __init__(self, uow_factory: BrowseUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def summary(self) -> LibrarySummary:
        async with self._uow_factory() as uow:
            return await uow.library.summary()

    async def followed(self, *, cursor: str | None, limit: int) -> Page[FollowedArtist]:
        async with self._uow_factory() as uow:
            return await uow.library.followed(cursor, limit)

    async def albums(self, *, cursor: str | None, limit: int) -> Page[SavedAlbum]:
        async with self._uow_factory() as uow:
            return await uow.library.albums(cursor, limit)

    async def tracks(self, *, cursor: str | None, limit: int) -> Page[LibraryTrack]:
        async with self._uow_factory() as uow:
            return await uow.library.tracks(cursor, limit)

    async def playlists(self, *, cursor: str | None, limit: int) -> Page[Playlist]:
        async with self._uow_factory() as uow:
            return await uow.library.playlists(cursor, limit)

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


def completeness(facts: EntryFacts) -> tuple[Completeness, ...]:
    """Say of every source how much of an artist or label has been collected.

    A source may have several records of one entry, each with a state of its own. A source
    with none of them is ``unlinked``: a job would have to search it by name.
    """
    found = [Completeness(walk.key.source, _state(walk), walk) for walk in facts.walks]
    linked = {walk.key.source for walk in facts.walks}
    found += [
        Completeness(source, CollectionState.unlinked)
        for source in CatalogSource
        if source not in linked
    ]
    order = list(CatalogSource)
    return tuple(
        sorted(found, key=lambda c: (order.index(c.source), c.facts.key if c.facts else ""))
    )


def _state(walk: WalkFacts) -> CollectionState:
    if not walk.tracked:
        return CollectionState.unknown
    if walk.completed_at is not None and not walk.missing:
        return CollectionState.complete
    # Releases that came some other way do not make a listing begun.
    if walk.started or walk.completed_at is not None:
        return CollectionState.partial
    return CollectionState.partial if walk.stored else CollectionState.not_collected


def _missing(kind: str, entry_id: object) -> EntryNotFoundError:
    return EntryNotFoundError(f"there is no {kind} {entry_id}")
