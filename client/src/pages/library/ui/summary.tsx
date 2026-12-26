import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { LoadLink } from '@/entities/collection';
import type { Prefill } from '@/entities/collection';
import { libraryQueries, useLibraryRepository } from '@/entities/library';
import type { LibrarySummary } from '@/entities/library';
import { formatCount } from '@/shared/lib/time';
import { Panel, QueryView } from '@/shared/ui';

import { setJob } from '../model/jobs';

import styles from './library-page.module.css';

interface Line {
  readonly name: string;
  readonly count: number;
  readonly former: number;
  readonly collected: string;
  readonly job: Prefill;
}

const linesOf = (summary: LibrarySummary): readonly Line[] => [
  {
    name: 'Followed artists',
    count: summary.followed_artists,
    former: summary.former_followed_artists,
    collected: `${formatCount(summary.followed_artists_walked)} with the whole catalogue collected`,
    job: setJob('followed_artists'),
  },
  {
    name: 'Saved albums',
    count: summary.saved_albums,
    former: summary.former_saved_albums,
    collected: `${formatCount(summary.saved_albums_stored)} stored in full`,
    job: setJob('saved_albums'),
  },
  {
    name: 'Saved tracks',
    count: summary.saved_tracks,
    former: summary.former_saved_tracks,
    collected: '',
    job: setJob('saved_tracks'),
  },
  {
    name: 'Playlists',
    count: summary.playlists,
    former: summary.former_playlists,
    collected: `${formatCount(summary.playlists_current)} with their newest tracks stored`,
    job: setJob('own_playlists'),
  },
];

/** How much the library holds, how much of it is collected, and the jobs that collect more. */
export function Summary(): ReactNode {
  const summary = useQuery(libraryQueries.summary(useLibraryRepository()));
  return (
    <Panel title="Spotify library" aside="As the latest scans read it">
      <QueryView query={summary} loading="Loading the library" failure="Could not load the library">
        {(found) => (
          <ul className={styles.rows}>
            {linesOf(found).map(({ name, count, former, collected, job }) => (
              <li key={name} className={styles.row} aria-label={name}>
                <b>{name}</b>
                <span className={styles.number}>{formatCount(count)}</span>
                <span className={styles.note}>
                  {[collected, former > 0 ? `${formatCount(former)} removed since` : '']
                    .filter(Boolean)
                    .join(', ')}
                </span>
                <LoadLink
                  prefill={job}
                  label={`Collect releases by artists of ${name.toLowerCase()}`}
                  className={styles.action}
                >
                  Collect releases
                </LoadLink>
              </li>
            ))}
          </ul>
        )}
      </QueryView>
    </Panel>
  );
}
