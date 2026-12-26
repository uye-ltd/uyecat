"""Which source records have been walked, and what of the library an entry is part of.

A record is walked when the listing of its source has been read to the end and every release it
showed has been fetched. A Spotify label is only a text, so nothing records its walk per entry.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, except_, func, or_, select, union

from uyecat.domain.models import (
    DataSource,
    TaskKind,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    CatalogSource,
)
from uyemanager.infra.db.bandcamp.models import (
    BandcampListingRow,
    BandcampReleaseRow,
    BandcampSyncStateRow,
)
from uyemanager.infra.db.browse.common import (
    LINKS,
    as_text,
    live,
    members,
)
from uyemanager.infra.db.catalog.models import (
    CatalogReleaseLabelRow,
    CatalogReleaseLinkRow,
    CatalogReleaseRow,
)
from uyemanager.infra.db.discogs.models import (
    DiscogsMasterListingRow,
    DiscogsMasterRow,
    DiscogsReleaseListingRow,
    DiscogsReleaseRow,
    DiscogsSyncStateRow,
)
from uyemanager.infra.db.models import (
    AlbumArtistRow,
    AlbumExternalIdRow,
    AlbumTrackRow,
    ArtistExternalIdRow,
    CatalogCompletionRow,
    TrackArtistRow,
)


def _discogs_walked(kind: CatalogKind) -> Select[Any]:
    state, listed, release = DiscogsSyncStateRow, DiscogsReleaseListingRow, DiscogsReleaseRow
    masters, master = DiscogsMasterListingRow, DiscogsMasterRow
    unfetched = (
        select(listed.target_id)
        .join(release, release.id == listed.release_id)
        .where(listed.target_type == kind.value, release.is_stub, release.gone_at.is_(None))
    )
    unlisted = (
        select(masters.target_id)
        .join(master, master.id == masters.master_id)
        .where(
            masters.target_type == kind.value,
            master.versions_completed_at.is_(None),
            master.gone_at.is_(None),
        )
    )
    return select(as_text(state.target_id)).where(
        state.target_type == kind.value,
        state.completed_at.is_not(None),
        state.target_id.not_in(unfetched),
        state.target_id.not_in(unlisted),
    )


def _bandcamp_walked() -> Select[Any]:
    state, listed, release = BandcampSyncStateRow, BandcampListingRow, BandcampReleaseRow
    unfetched = (
        select(listed.account_id)
        .join(
            release,
            and_(release.item_type == listed.item_type, release.id == listed.release_id),
        )
        .where(release.is_stub, release.gone_at.is_(None))
    )
    return select(as_text(state.account_id)).where(
        state.completed_at.is_not(None), state.account_id.not_in(unfetched)
    )


def walked(kind: CatalogKind) -> ColumnElement[bool]:
    """Say of a link row of artists or labels whether its record has been walked."""
    link, _ = LINKS[kind]
    discogs = and_(link.source == CatalogSource.discogs, link.source_key.in_(_discogs_walked(kind)))
    if kind is CatalogKind.artist:
        spotify = (
            select(ArtistExternalIdRow.external_id)
            .join(
                CatalogCompletionRow,
                CatalogCompletionRow.artist_id == ArtistExternalIdRow.artist_id,
            )
            .where(ArtistExternalIdRow.source == DataSource.spotify)
        )
        return or_(
            discogs,
            and_(link.source == CatalogSource.spotify, link.source_key.in_(spotify)),
            # The key is the account and the credit; the walk is of the account.
            and_(
                link.source == CatalogSource.bandcamp,
                func.split_part(link.source_key, ":", 1).in_(_bandcamp_walked()),
            ),
        )
    account = func.split_part(link.source_key, ":", 2)
    return or_(
        discogs,
        and_(
            link.source == CatalogSource.bandcamp,
            link.source_key.startswith("account:"),
            account.in_(_bandcamp_walked()),
        ),
    )


def counts_for_collected(kind: CatalogKind) -> ColumnElement[bool]:
    """Select the links whose walk can be told."""
    link, _ = LINKS[kind]
    if kind is CatalogKind.artist:
        return live(link)
    return and_(live(link), link.source != CatalogSource.spotify)


def followed_artist_ids(*, past: bool = False) -> Select[Any]:
    """Select the catalog ids of the followed artists, or of those followed earlier."""
    link, column = LINKS[CatalogKind.artist]
    followed = members(TaskKind.followed_artists, "artist", past=past).subquery()
    ids = ArtistExternalIdRow
    return (
        select(column)
        .join(
            ids,
            and_(ids.external_id == link.source_key, ids.source == DataSource.spotify),
        )
        .join(followed, followed.c.entity_id == ids.artist_id)
        .where(link.source == CatalogSource.spotify, live(link))
    )


def saved_artist_ids(*, past: bool = False) -> Select[Any]:
    """Select the catalog ids of artists followed, or credited on a saved album or track.

    *past* takes the follows and saves that are no longer there, whatever else is.
    """
    link, column = LINKS[CatalogKind.artist]
    albums = members(TaskKind.saved_albums, "album", past=past).subquery()
    tracks = members(TaskKind.saved_tracks, "track", past=past).subquery()
    followed = members(TaskKind.followed_artists, "artist", past=past).subquery()
    artists = union(
        select(followed.c.entity_id.label("artist_id")),
        select(AlbumArtistRow.artist_id).join(
            albums, albums.c.entity_id == AlbumArtistRow.album_id
        ),
        select(TrackArtistRow.artist_id).join(
            tracks, tracks.c.entity_id == TrackArtistRow.track_id
        ),
    ).subquery()
    ids = ArtistExternalIdRow
    return (
        select(column)
        .join(ids, and_(ids.external_id == link.source_key, ids.source == DataSource.spotify))
        .join(artists, artists.c.artist_id == ids.artist_id)
        .where(link.source == CatalogSource.spotify, live(link))
    )


def saved_release_ids(*, tracks: bool = False, past: bool = False) -> Select[Any]:
    """Select the catalog releases that are saved albums, or with *tracks* hold a saved track."""
    link = CatalogReleaseLinkRow
    albums = select(members(TaskKind.saved_albums, "album", past=past).subquery().c.entity_id)
    if tracks:
        saved = members(TaskKind.saved_tracks, "track", past=past).subquery()
        albums = union(  # type: ignore[assignment]
            albums,
            select(AlbumTrackRow.album_id).join(saved, saved.c.entity_id == AlbumTrackRow.track_id),
        )
    ids = AlbumExternalIdRow
    return (
        select(link.release_id)
        .join(ids, and_(ids.external_id == link.source_key, ids.source == DataSource.spotify))
        .where(link.source == CatalogSource.spotify, live(link), ids.album_id.in_(albums))
    )


def saved_group_ids(*, past: bool = False) -> Select[Any]:
    release = CatalogReleaseRow
    return select(release.group_id).where(release.id.in_(saved_release_ids(past=past)))


def saved_label_ids(*, past: bool = False) -> Select[Any]:
    """Select the labels with a saved album, or a release holding a saved track."""
    label = CatalogReleaseLabelRow
    return select(label.label_id).where(
        label.release_id.in_(saved_release_ids(tracks=True, past=past))
    )


def no_longer(ids: Callable[..., Select[Any]]) -> Select[Any]:
    """Select what *ids* gives of earlier scans and not of the current library."""
    found = except_(ids(past=True), ids()).subquery()
    return select(next(iter(found.c)))
