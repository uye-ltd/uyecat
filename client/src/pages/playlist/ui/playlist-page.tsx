import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { LoadLink } from '@/entities/collection';
import { libraryQueries, useLibraryRepository } from '@/entities/library';
import type { Playlist } from '@/entities/library';
import { PlayButton, playlistContext } from '@/entities/playback';
import { isApiError } from '@/shared/api';
import { AppLink } from '@/shared/lib/navigation';
import { formatCount } from '@/shared/lib/time';
import { Cover, EmptyState, LoadMore, Panel, QueryView, Status } from '@/shared/ui';
import { LibraryTracks } from '@/widgets/library-tracks';

import styles from './playlist-page.module.css';

function Header({ playlist }: { readonly playlist: Playlist }): ReactNode {
  const { spotify_id, name, own, owner_name, tracks_stored, total_tracks, url } = playlist;
  const address = url ?? `https://open.spotify.com/playlist/${spotify_id}`;
  return (
    <div className={styles.header}>
      <Cover src={playlist.cover_url} of={name} size="lg" />
      <div className={styles.facts}>
        <p className={styles.note}>Playlist</p>
        <h1>{name}</h1>
        <p>{own === true ? 'Yours' : `By ${owner_name ?? 'unknown'}`}</p>
        <p>
          {formatCount(tracks_stored)} of {formatCount(total_tracks)} tracks stored
        </p>
        <p>
          <Status tone={playlist.items_current ? 'ok' : 'warning'}>
            {playlist.items_current
              ? 'The newest version is stored'
              : 'The newest version is not stored'}
          </Status>
        </p>
        <p>
          <PlayButton
            request={{
              context: playlistContext(spotify_id),
              page: `/library/playlists/${encodeURIComponent(spotify_id)}`,
            }}
            label={`Play ${name}`}
            size="md"
          >
            Play
          </PlayButton>
        </p>
        <p>
          <a href={address} target="_blank" rel="noreferrer">
            Open at Spotify
          </a>
        </p>
        <p>
          <LoadLink
            className={styles.action}
            prefill={{
              goal: 'playlist',
              sources: ['spotify'],
              query: address,
              subjects: { spotify: { key: spotify_id, name, url: address } },
            }}
          >
            Collect releases by its artists
          </LoadLink>
        </p>
      </div>
    </div>
  );
}

function Tracks({ id }: { readonly id: string }): ReactNode {
  const list = useInfiniteQuery(libraryQueries.playlistTracks(useLibraryRepository(), id));
  return (
    <Panel title="Tracks">
      <QueryView
        query={{
          data: list.data?.pages.flatMap((page) => page.items),
          error: list.error,
          refetch: list.refetch,
        }}
        loading="Loading tracks"
        failure="Could not load tracks"
      >
        {(tracks) =>
          tracks.length === 0 ? (
            <p className={styles.empty}>No tracks of it are stored.</p>
          ) : (
            <>
              <LibraryTracks label="Tracks of the playlist" tracks={tracks} playlist={id} />
              <LoadMore query={list} />
            </>
          )
        }
      </QueryView>
    </Panel>
  );
}

/** One playlist of the library with its tracks in order. */
export function PlaylistPage({ playlistId }: { readonly playlistId: string }): ReactNode {
  const playlist = useQuery(libraryQueries.playlist(useLibraryRepository(), playlistId));
  if (isApiError(playlist.error, 404)) {
    return (
      <>
        <h1>No such playlist</h1>
        <EmptyState
          title="No scan has stored this playlist"
          action={
            <AppLink to="/library" className={styles.action}>
              Back to my library
            </AppLink>
          }
        >
          It may have been collected under another address, or never.
        </EmptyState>
      </>
    );
  }
  return (
    <QueryView
      query={playlist}
      loading="Loading the playlist"
      failure="Could not load the playlist"
    >
      {(found) => (
        <>
          <Header playlist={found} />
          <Tracks id={playlistId} />
        </>
      )}
    </QueryView>
  );
}
