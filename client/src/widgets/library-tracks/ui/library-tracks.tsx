import type { ReactNode } from 'react';

import { TrackLink } from '@/entities/collection';
import type { LibraryTrack } from '@/entities/library';
import { formatLength, formatMoment } from '@/shared/lib/time';
import { DataTable } from '@/shared/ui';
import type { DataTableColumn } from '@/shared/ui';

import styles from './library-tracks.module.css';

const COLUMNS: readonly DataTableColumn<LibraryTrack>[] = [
  {
    id: 'title',
    header: 'Title',
    cell: (track) => (
      <>
        <TrackLink id={track.track_id} className={styles.title}>
          {track.title}
        </TrackLink>
        <span className={styles.phone}>
          {[track.artists.join(', '), track.album].filter(Boolean).join(' · ')}
        </span>
      </>
    ),
  },
  { id: 'artists', header: 'Artists', optional: true, cell: ({ artists }) => artists.join(', ') },
  { id: 'album', header: 'Album', optional: true, cell: ({ album }) => album },
  {
    id: 'length',
    header: 'Length',
    numeric: true,
    cell: ({ duration_ms }) => formatLength(duration_ms),
  },
  { id: 'isrc', header: 'ISRC', optional: true, cell: ({ isrc }) => isrc ?? '–' },
  {
    id: 'added',
    header: 'Saved',
    numeric: true,
    optional: true,
    cell: ({ added_at }) =>
      added_at === null ? '–' : <time dateTime={added_at}>{formatMoment(added_at)}</time>,
  },
];

const PLACE: DataTableColumn<LibraryTrack> = {
  id: 'place',
  header: '#',
  cell: ({ position }) => (position === null ? '' : position + 1),
};

/** Tracks of the library: the saved ones, or with `ordered` those of a playlist in its order. */
export function LibraryTracks({
  label,
  tracks,
  ordered = false,
}: {
  readonly label: string;
  readonly tracks: readonly LibraryTrack[];
  readonly ordered?: boolean | undefined;
}): ReactNode {
  return (
    <DataTable
      label={label}
      columns={ordered ? [PLACE, ...COLUMNS] : COLUMNS}
      rows={tracks}
      // A playlist may hold a track twice; its place tells the two apart.
      rowKey={(track) => `${track.spotify_id} ${String(track.position)}`}
    />
  );
}
