import { useInfiniteQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { EntryLink, LoadLink, ReleaseLink } from '@/entities/collection';
import { libraryQueries, useLibraryRepository } from '@/entities/library';
import type { FollowedArtist, Playlist, SavedAlbum } from '@/entities/library';
import { albumContext, artistContext, PlayButton, playlistContext } from '@/entities/playback';
import { AppLink } from '@/shared/lib/navigation';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Cover, DataTable, LoadMore, QueryView } from '@/shared/ui';
import type { DataTableColumn, ViewedQuery } from '@/shared/ui';
import { LibraryTracks } from '@/widgets/library-tracks';

import { artistJob } from '../model/jobs';
import type { LibraryView } from '../model/view';

import styles from './library-page.module.css';

const when = (at: string) => <time dateTime={at}>{formatMoment(at)}</time>;

/** Zero before its own collection says nothing: the catalog may hold releases from other runs. */
const notCollected = ({ releases_stored, collected_at }: FollowedArtist) =>
  releases_stored === 0 && collected_at === null;

const ARTISTS: readonly DataTableColumn<FollowedArtist>[] = [
  {
    id: 'play',
    header: 'Play',
    cell: ({ spotify_id, artist_id, name }) => (
      <PlayButton
        request={{
          context: artistContext(spotify_id),
          page: artist_id === null ? '/library' : `/artists/${String(artist_id)}`,
        }}
        label={`Play popular tracks of ${name}`}
      />
    ),
  },
  {
    id: 'name',
    header: 'Name',
    cell: (artist) => (
      <>
        <EntryLink kind="artist" id={artist.artist_id} className={styles.title}>
          {artist.name}
        </EntryLink>
        <span className={styles.phone}>
          {notCollected(artist)
            ? 'Not collected yet'
            : `${formatCount(artist.releases_stored)} releases stored`}
        </span>
      </>
    ),
  },
  {
    id: 'stored',
    header: 'Releases stored',
    numeric: true,
    optional: true,
    cell: (artist) => (notCollected(artist) ? '–' : formatCount(artist.releases_stored)),
  },
  {
    id: 'collected',
    header: 'Collected',
    cell: ({ collected_at, spotify_id, name, url }) =>
      collected_at === null ? (
        <LoadLink
          prefill={artistJob(spotify_id, name, url ?? '')}
          label={`Load ${name}`}
          className={styles.action}
        >
          Load
        </LoadLink>
      ) : (
        when(collected_at)
      ),
  },
  {
    id: 'since',
    header: 'Followed since',
    numeric: true,
    optional: true,
    cell: ({ since }) => when(since),
  },
];

const ALBUMS: readonly DataTableColumn<SavedAlbum>[] = [
  {
    id: 'play',
    header: 'Play',
    cell: ({ spotify_id, group_id, title }) => (
      <PlayButton
        request={{
          context: albumContext(spotify_id),
          page: group_id === null ? '/library?view=albums' : `/releases/${String(group_id)}`,
        }}
        label={`Play ${title}`}
      />
    ),
  },
  {
    id: 'cover',
    header: 'Cover',
    cell: ({ cover_url, title }) => <Cover src={cover_url} of={title} />,
  },
  {
    id: 'title',
    header: 'Title',
    cell: (album) => (
      <>
        <ReleaseLink id={album.group_id} className={styles.title}>
          {album.title}
        </ReleaseLink>
        <span className={styles.phone}>{album.artists.join(', ')}</span>
      </>
    ),
  },
  { id: 'artists', header: 'Artists', optional: true, cell: ({ artists }) => artists.join(', ') },
  {
    id: 'tracks',
    header: 'Tracks stored',
    numeric: true,
    cell: (album) => `${formatCount(album.tracks_stored)} of ${formatCount(album.total_tracks)}`,
  },
  {
    id: 'saved',
    header: 'Saved',
    numeric: true,
    optional: true,
    cell: ({ added_at }) => when(added_at),
  },
];

const stored = ({ tracks_stored, total_tracks, items_current }: Playlist) =>
  `${formatCount(tracks_stored)} of ${formatCount(total_tracks)}${items_current ? '' : ', out of date'}`;

const PLAYLISTS: readonly DataTableColumn<Playlist>[] = [
  {
    id: 'play',
    header: 'Play',
    cell: ({ spotify_id, name }) => (
      <PlayButton
        request={{
          context: playlistContext(spotify_id),
          page: `/library/playlists/${encodeURIComponent(spotify_id)}`,
        }}
        label={`Play ${name}`}
      />
    ),
  },
  {
    id: 'cover',
    header: 'Cover',
    optional: true,
    cell: ({ cover_url, name }) => <Cover src={cover_url} of={name} />,
  },
  {
    id: 'name',
    header: 'Name',
    cell: (playlist) => (
      <>
        <AppLink
          to={`/library/playlists/${encodeURIComponent(playlist.spotify_id)}`}
          className={styles.title}
        >
          {playlist.name}
        </AppLink>
        <span className={styles.phone}>
          {playlist.own === true ? 'Yours' : playlist.owner_name}
        </span>
      </>
    ),
  },
  {
    id: 'owner',
    header: 'By',
    optional: true,
    cell: ({ own, owner_name }) => (own === true ? 'You' : (owner_name ?? '–')),
  },
  { id: 'tracks', header: 'Tracks stored', numeric: true, cell: stored },
];

interface Paged<Item> {
  readonly pages: readonly { readonly items: readonly Item[] }[];
}

/** A list of the library, a page at a time. */
function Pages<Item>({
  list,
  what,
  empty,
  table,
}: {
  readonly list: Omit<ViewedQuery<Paged<Item>>, 'data'> & {
    readonly data: Paged<Item> | undefined;
  } & Parameters<typeof LoadMore>[0]['query'];
  /** Such as "saved albums". */
  readonly what: string;
  readonly empty: string;
  readonly table: (items: readonly Item[]) => ReactNode;
}): ReactNode {
  return (
    <QueryView
      query={{
        data: list.data?.pages.flatMap((page) => page.items),
        error: list.error,
        refetch: list.refetch,
      }}
      loading={`Loading ${what}`}
      failure={`Could not load ${what}`}
    >
      {(items) =>
        items.length === 0 ? (
          <p className={styles.empty}>{empty}</p>
        ) : (
          <>
            {table(items)}
            <LoadMore query={list} />
          </>
        )
      }
    </QueryView>
  );
}

const NONE = 'No scan has found any. A job on the library reads it.';

function Artists({ past }: { readonly past: boolean }): ReactNode {
  const list = useInfiniteQuery(libraryQueries.followed(useLibraryRepository(), past));
  const label = past ? 'Artists no longer followed' : 'Followed artists';
  return (
    <Pages
      list={list}
      what="followed artists"
      empty={NONE}
      table={(items) => (
        <DataTable label={label} columns={ARTISTS} rows={items} rowKey={(a) => a.spotify_id} />
      )}
    />
  );
}

function Albums({ past }: { readonly past: boolean }): ReactNode {
  const list = useInfiniteQuery(libraryQueries.albums(useLibraryRepository(), past));
  const label = past ? 'Albums no longer saved' : 'Saved albums';
  return (
    <Pages
      list={list}
      what="saved albums"
      empty={NONE}
      table={(items) => (
        <DataTable label={label} columns={ALBUMS} rows={items} rowKey={(a) => a.spotify_id} />
      )}
    />
  );
}

function Tracks({ past }: { readonly past: boolean }): ReactNode {
  const list = useInfiniteQuery(libraryQueries.tracks(useLibraryRepository(), past));
  return (
    <Pages
      list={list}
      what="saved tracks"
      empty={NONE}
      table={(items) => (
        <LibraryTracks label={past ? 'Tracks no longer saved' : 'Saved tracks'} tracks={items} />
      )}
    />
  );
}

function Playlists({ past }: { readonly past: boolean }): ReactNode {
  const list = useInfiniteQuery(libraryQueries.playlists(useLibraryRepository(), past));
  const label = past ? 'Playlists no longer in the library' : 'Playlists';
  return (
    <Pages
      list={list}
      what="playlists"
      empty={NONE}
      table={(items) => (
        <DataTable label={label} columns={PLAYLISTS} rows={items} rowKey={(p) => p.spotify_id} />
      )}
    />
  );
}

const LISTS = { artists: Artists, albums: Albums, tracks: Tracks, playlists: Playlists } as const;

/** One list of the library, with what was there earlier kept apart and read on demand. */
export function LibraryList({
  view,
  former,
}: {
  readonly view: LibraryView;
  /** How many of it were there earlier and are not now. */
  readonly former: number;
}): ReactNode {
  const List = LISTS[view];
  const [open, setOpen] = useState(false);
  return (
    <>
      <List past={false} />
      {former > 0 && (
        <details
          className={styles.former}
          onToggle={(event) => {
            setOpen(event.currentTarget.open);
          }}
        >
          <summary>Removed since ({formatCount(former)})</summary>
          {open && <List past />}
        </details>
      )}
    </>
  );
}
