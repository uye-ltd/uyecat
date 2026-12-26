import {
  libraryAlbums,
  libraryArtists,
  libraryPlaylist,
  libraryPlaylists,
  libraryPlaylistTracks,
  libraryShow,
  libraryTracks,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { LibraryRepository } from '../model/library';

/** A page of a list, current or past; the cursor is left out for the first one. */
const asked = (past: boolean, cursor: string | null) => ({
  past,
  ...(cursor === null ? {} : { cursor }),
});

/** Library repository backed by `/api/v1/library`. */
export function createHttpLibraryRepository(client: ApiClient): LibraryRepository {
  const options = { client, throwOnError: true } as const;
  return {
    summary: async () => (await libraryShow(options)).data,
    followed: async (past, cursor) =>
      (await libraryArtists({ ...options, query: asked(past, cursor) })).data,
    albums: async (past, cursor) =>
      (await libraryAlbums({ ...options, query: asked(past, cursor) })).data,
    tracks: async (past, cursor) =>
      (await libraryTracks({ ...options, query: asked(past, cursor) })).data,
    playlists: async (past, cursor) =>
      (await libraryPlaylists({ ...options, query: asked(past, cursor) })).data,
    playlist: async (id) => (await libraryPlaylist({ ...options, path: { playlist_id: id } })).data,
    playlistTracks: async (id, cursor) =>
      (
        await libraryPlaylistTracks({
          ...options,
          path: { playlist_id: id },
          query: cursor === null ? {} : { cursor },
        })
      ).data,
  };
}
