import { useQuery } from '@tanstack/react-query';
import { Fragment } from 'react';
import type { ReactNode } from 'react';

import {
  collectionQueries,
  EntryLink,
  ReleaseLink,
  useCollectionRepository,
} from '@/entities/collection';
import type { Release } from '@/entities/collection';
import { formatMoment } from '@/shared/lib/time';
import { Panel, QueryView, sourceName } from '@/shared/ui';

import styles from './recent-panel.module.css';

const SHOWN = 5;

const TYPES: Readonly<Record<Release['type'], string>> = {
  album: 'album',
  ep: 'EP',
  single: 'single',
  compilation: 'compilation',
  unknown: 'release',
};

function Entry({ release }: { readonly release: Release }): ReactNode {
  const { artists, title, type, sources, added_at, discogs_fetched_at } = release;
  return (
    <li className={styles.item}>
      <span className={styles.what}>
        <b>
          {artists.map((artist, place) => (
            <Fragment key={artist.id ?? artist.name}>
              {place > 0 && ', '}
              <EntryLink kind="artist" id={artist.id}>
                {artist.name}
              </EntryLink>
            </Fragment>
          ))}
        </b>
        <span className={styles.note}>
          <ReleaseLink id={release.id}>{title}</ReleaseLink>, {TYPES[type]}
        </span>
        {discogs_fetched_at !== null && (
          <span className={styles.note}>Discogs data of {formatMoment(discogs_fetched_at)}</span>
        )}
      </span>
      <span className={styles.when}>
        <span>{sources.map(sourceName).join(', ')}</span>
        <span>{formatMoment(added_at)}</span>
      </span>
    </li>
  );
}

/** The releases the catalog has got last. */
export function RecentPanel({ builtAt }: { readonly builtAt: string | null }): ReactNode {
  const recent = useQuery(
    collectionQueries.recentReleases(useCollectionRepository(), builtAt, SHOWN),
  );
  return (
    <Panel title="Recently added">
      <QueryView query={recent} loading="Loading new releases" failure="Could not load releases">
        {(releases) =>
          releases.length === 0 ? (
            <p className={styles.empty}>No releases in the catalog yet.</p>
          ) : (
            <ul className={styles.list}>
              {releases.map((release) => (
                <Entry key={release.id} release={release} />
              ))}
            </ul>
          )
        }
      </QueryView>
    </Panel>
  );
}
