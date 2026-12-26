import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';

import { DiscogsNote, EntryLink, RELEASE_TYPES } from '@/entities/collection';
import type { EntryKind, Named, SearchResults } from '@/entities/collection';
import { Panel, sourceName } from '@/shared/ui';

import styles from './search-page.module.css';

const sources = (found: readonly Named['sources'][number][]) => found.map(sourceName).join(', ');

function Entries({
  kind,
  title,
  found,
  q,
}: {
  readonly kind: EntryKind;
  readonly title: string;
  readonly found: readonly Named[];
  readonly q: string;
}): ReactNode {
  return found.length === 0 ? null : (
    <Panel title={title}>
      <ul className={styles.list}>
        {found.map((entry) => (
          <li key={entry.id ?? entry.name} className={styles.item}>
            <EntryLink kind={kind} id={entry.id} className={styles.link}>
              <b>{entry.name}</b>
              <span className={styles.note}>{sources(entry.sources)}</span>
              <DiscogsNote at={entry.discogs_fetched_at} />
            </EntryLink>
          </li>
        ))}
      </ul>
      <p className={styles.all}>
        <Link to={kind === 'artist' ? '/artists' : '/labels'} search={{ q }}>
          All {title.toLowerCase()} matching “{q}”
        </Link>
      </p>
    </Panel>
  );
}

// Releases and tracks have no pages yet, so they are not links.
function Releases({ found }: { readonly found: SearchResults['releases'] }): ReactNode {
  return found.length === 0 ? null : (
    <Panel title="Releases">
      <ul className={styles.list}>
        {found.map((release) => (
          <li key={release.id} className={styles.item}>
            <b>{release.title}</b>
            <span className={styles.note}>
              {[
                release.artists.map(({ name }) => name).join(', '),
                RELEASE_TYPES[release.type],
                release.year,
                sources(release.sources),
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
            <DiscogsNote at={release.discogs_fetched_at} />
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Tracks({ found }: { readonly found: SearchResults['tracks'] }): ReactNode {
  return found.length === 0 ? null : (
    <Panel title="Tracks">
      <ul className={styles.list}>
        {found.map((track) => (
          <li key={track.id} className={styles.item}>
            <b>{track.title}</b>
            <span className={styles.note}>
              {[track.artists.join(', '), track.release_title, sourceName(track.source)]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** The best matches of every kind. */
export function Results({
  results,
  q,
}: {
  readonly results: SearchResults;
  readonly q: string;
}): ReactNode {
  const { artists, labels, releases, tracks } = results;
  if (artists.length + labels.length + releases.length + tracks.length === 0) {
    return <p className={styles.note}>Nothing in the catalog matches “{q}”.</p>;
  }
  return (
    <div className={styles.results}>
      <Entries kind="artist" title="Artists" found={artists} q={q} />
      <Entries kind="label" title="Labels" found={labels} q={q} />
      <Releases found={releases} />
      <Tracks found={tracks} />
    </div>
  );
}
