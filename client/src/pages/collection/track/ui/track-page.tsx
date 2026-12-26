import { useQuery } from '@tanstack/react-query';
import { Fragment } from 'react';
import type { ReactNode } from 'react';

import {
  collectionQueries,
  DiscogsNote,
  EntryLink,
  matchWords,
  MissingRecord,
  RELEASE_TYPES,
  ReleaseLink,
  useCollectionRepository,
} from '@/entities/collection';
import type { TrackDetail } from '@/entities/collection';
import { ElsewhereLink, PlayButton, spotifyId, trackUri } from '@/entities/playback';
import { isApiError } from '@/shared/api';
import { formatLength, formatMoment } from '@/shared/lib/time';
import { Cover, DataTable, Panel, QueryView, sourceName } from '@/shared/ui';
import type { DataTableColumn, Source } from '@/shared/ui';
import { OwnData } from '@/widgets/own-data';

import styles from './track-page.module.css';

type Appearance = TrackDetail['appearances'][number];

const APPEARANCES: readonly DataTableColumn<Appearance>[] = [
  {
    id: 'cover',
    header: 'Cover',
    optional: true,
    cell: ({ cover_url, title }) => <Cover src={cover_url} of={title} />,
  },
  {
    id: 'title',
    header: 'Release',
    cell: (found) => (
      <>
        <ReleaseLink id={found.group_id} className={styles.title}>
          {found.title}
        </ReleaseLink>
        <span className={styles.phone}>
          {[RELEASE_TYPES[found.type], found.released, sourceName(found.source)]
            .filter(Boolean)
            .join(' · ')}
        </span>
      </>
    ),
  },
  { id: 'type', header: 'Type', optional: true, cell: ({ type }) => RELEASE_TYPES[type] },
  { id: 'released', header: 'Released', optional: true, cell: (found) => found.released ?? '–' },
  {
    id: 'place',
    header: 'Disc and track',
    numeric: true,
    cell: ({ disc_number, track_number }) => `${String(disc_number)}-${String(track_number)}`,
  },
  {
    id: 'source',
    header: 'Source',
    optional: true,
    cell: ({ source, url }) =>
      url === null ? (
        sourceName(source)
      ) : (
        <a href={url} target="_blank" rel="noreferrer">
          {sourceName(source)}
        </a>
      ),
  },
];

function Listen({ detail }: { readonly detail: TrackDetail }): ReactNode {
  const { track, sources } = detail;
  const id = sources.map(({ key }) => spotifyId(key)).find((found) => found !== null);
  if (id !== undefined) {
    const uri = trackUri(id);
    return (
      <p>
        <PlayButton
          request={{
            uris: [uri],
            page: `/tracks/${String(track.id)}`,
            trackPages: { [uri]: `/tracks/${String(track.id)}` },
          }}
          label={`Play ${track.title}`}
          size="md"
        >
          Play
        </PlayButton>
      </p>
    );
  }
  const url = sources.find(({ key, url }) => key.startsWith('bandcamp:') && url !== null)?.url;
  return url === undefined || url === null ? null : (
    <p>
      <ElsewhereLink href={url} source="Bandcamp" className={styles.inline} />
    </p>
  );
}

function Header({ detail }: { readonly detail: TrackDetail }): ReactNode {
  const { track, artist_entries, tags, labels } = detail;
  const facts = [
    ...(track.duration_ms === null ? [] : [formatLength(track.duration_ms)]),
    track.year,
    track.isrc === null ? 'no ISRC' : `ISRC ${track.isrc}`,
    ...(track.explicit === true ? ['explicit'] : []),
  ];
  return (
    <div className={styles.header}>
      <p className={styles.note}>Track</p>
      <h1>{track.title}</h1>
      <p>
        {artist_entries.length === 0
          ? track.artists.join(', ')
          : artist_entries.map((artist, place) => (
              <Fragment key={artist.id ?? artist.name}>
                {place > 0 && ', '}
                <EntryLink kind="artist" id={artist.id} className={styles.inline}>
                  {artist.name}
                </EntryLink>
                <DiscogsNote at={artist.discogs_fetched_at} />
              </Fragment>
            ))}
      </p>
      <p className={styles.note}>{facts.filter(Boolean).join(' · ')}</p>
      <Listen detail={detail} />
      {labels.length > 0 && <p>Labels: {labels.join(', ')}</p>}
      {tags.length > 0 && <p>Tags: {tags.join(', ')}</p>}
      <p className={styles.note}>In the catalog since {formatMoment(track.added_at)}</p>
    </div>
  );
}

function SourceTracks({ sources }: { readonly sources: TrackDetail['sources'] }): ReactNode {
  return (
    <Panel title="Source tracks">
      <ul className={styles.rows}>
        {sources.map((found) => {
          const name = sourceName(found.key.split(':')[0] as Source);
          return (
            <li key={found.key} className={styles.row} aria-label={`${name} ${found.key}`}>
              <p>
                <b>{name}</b>{' '}
                {found.url === null ? (
                  found.key
                ) : (
                  <a href={found.url} target="_blank" rel="noreferrer">
                    {found.key}
                  </a>
                )}
              </p>
              <p className={styles.note}>{matchWords(found.method)}</p>
              {found.fetched_at !== null && (
                <p className={styles.note}>Fetched {formatMoment(found.fetched_at)}</p>
              )}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}

/** One recording: the tracks of the sources it is made of and the releases that list it. */
export function TrackPage({ trackId }: { readonly trackId: number }): ReactNode {
  const track = useQuery(collectionQueries.track(useCollectionRepository(), trackId));
  if (!Number.isInteger(trackId) || trackId < 1 || isApiError(track.error, 404)) {
    return <MissingRecord what="track" />;
  }
  return (
    <QueryView query={track} loading="Loading the track" failure="Could not load the track">
      {(detail) => (
        <>
          <Header detail={detail} />
          <OwnData kind="track" id={detail.track.id} />
          <div className={styles.grid}>
            <Panel title="Appears on">
              <DataTable
                label="Releases that list it"
                columns={APPEARANCES}
                rows={detail.appearances}
                rowKey={(found) => `${found.source} ${found.release_key} ${String(found.position)}`}
              />
            </Panel>
            <SourceTracks sources={detail.sources} />
          </div>
        </>
      )}
    </QueryView>
  );
}
