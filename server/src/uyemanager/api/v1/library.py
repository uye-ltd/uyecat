from fastapi import APIRouter

from uyemanager.api.dependencies import (
    Context,
)
from uyemanager.api.errors import (
    problem_responses,
)
from uyemanager.api.v1.params import (
    Cursor,
    Limit,
    SpotifyId,
)
from uyemanager.api.v1.schemas.library import (
    FollowedArtistPage,
    LibrarySummaryOut,
    LibraryTrackPage,
    PlaylistOut,
    PlaylistPage,
    SavedAlbumPage,
)

router = APIRouter(prefix="/library", tags=["library"], responses=problem_responses(404))


@router.get("")
async def show(context: Context) -> LibrarySummaryOut:
    """Return how much the Spotify library holds and how much of it is collected."""
    return LibrarySummaryOut.model_validate(await context.collection.summary())


@router.get("/artists")
async def artists(context: Context, cursor: Cursor = None, limit: Limit = 50) -> FollowedArtistPage:
    """List the followed artists, the latest first."""
    page = await context.collection.followed(cursor=cursor, limit=limit)
    return FollowedArtistPage.model_validate(page)


@router.get("/albums")
async def albums(context: Context, cursor: Cursor = None, limit: Limit = 50) -> SavedAlbumPage:
    """List the saved albums, the latest first."""
    page = await context.collection.albums(cursor=cursor, limit=limit)
    return SavedAlbumPage.model_validate(page)


@router.get("/tracks")
async def tracks(context: Context, cursor: Cursor = None, limit: Limit = 50) -> LibraryTrackPage:
    """List the saved tracks, the latest first."""
    page = await context.collection.tracks(cursor=cursor, limit=limit)
    return LibraryTrackPage.model_validate(page)


@router.get("/playlists")
async def playlists(context: Context, cursor: Cursor = None, limit: Limit = 50) -> PlaylistPage:
    """List the playlists of the library by name."""
    page = await context.collection.playlists(cursor=cursor, limit=limit)
    return PlaylistPage.model_validate(page)


@router.get("/playlists/{playlist_id}")
async def playlist(playlist_id: SpotifyId, context: Context) -> PlaylistOut:
    return PlaylistOut.model_validate(await context.collection.playlist(playlist_id))


@router.get("/playlists/{playlist_id}/tracks", name="playlist-tracks")
async def playlist_tracks(
    playlist_id: SpotifyId, context: Context, cursor: Cursor = None, limit: Limit = 100
) -> LibraryTrackPage:
    """List the tracks of a playlist in its order."""
    page = await context.collection.playlist_tracks(playlist_id, cursor=cursor, limit=limit)
    return LibraryTrackPage.model_validate(page)
