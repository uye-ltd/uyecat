import { Fragment, useState } from 'react';
import type { ReactNode } from 'react';

import { DiscogsNote, EntryLink, LoadLink, TrackLink } from '@/entities/collection';
import type { Edition, EditionRecord, Release, SourceId } from '@/entities/collection';
import { PlayButton, trackUri } from '@/entities/playback';
import type { PlayRequest } from '@/entities/playback';
import { AppLink } from '@/shared/lib/navigation';
import { formatLength, formatMoment } from '@/shared/lib/time';
import { Cover, DataTable, sourceName } from '@/shared/ui';
import type { DataTableColumn } from '@/shared/ui';

import { playOfRecord } from '../model/play';

import styles from './release-page.module.css';

type Track = EditionRecord['tracks'][number];

const sourceOf = (key: string) => key.split(':')[0] as SourceId;

/** Who is heard on a track beside the artists of the release. */
function guestsOf(track: Track, release: Release) {
  return track.artists.filter(
    ({ id, name }) =>
      !release.artists.some((artist) => (id === null ? artist.name === name : artist.id === id)),
  );
}

function Guests({
  track,
  release,
}: {
  readonly track: Track;
  readonly release: Release;
}): ReactNode {
  return guestsOf(track, release).map((guest, place) => (
    <Fragment key={guest.id ?? guest.name}>
      {place > 0 && ', '}
      <EntryLink kind="artist" id={guest.id}>
        {guest.name}
      </EntryLink>
    </Fragment>
  ));
}

function columns(release: Release): DataTableColumn<Track>[] {
  return [
    { id: 'number', header: '#', cell: ({ number }) => number },
    {
      id: 'title',
      header: 'Title',
      cell: (track) => {
        const guests = guestsOf(track, release);
        return (
          <>
            <TrackLink id={track.track_id} className={styles.title}>
              {track.title}
            </TrackLink>
            <span className={styles.phone}>
              {[
                ...(guests.length > 0 ? [`with ${guests.map(({ name }) => name).join(', ')}`] : []),
                ...(track.isrc === null ? [] : [`ISRC ${track.isrc}`]),
              ].join(' · ')}
            </span>
          </>
        );
      },
    },
    {
      id: 'guests',
      header: 'Guests',
      optional: true,
      cell: (track) => <Guests track={track} release={release} />,
    },
    { id: 'isrc', header: 'ISRC', optional: true, cell: ({ isrc }) => isrc ?? '–' },
    {
      id: 'length',
      header: 'Length',
      numeric: true,
      cell: ({ duration_ms }) => formatLength(duration_ms),
    },
  ];
}

function playColumn(request: PlayRequest): DataTableColumn<Track> {
  return {
    id: 'play',
    header: 'Play',
    cell: ({ spotify_id, title }) =>
      spotify_id === null ? null : (
        <PlayButton
          request={{ ...request, offset: trackUri(spotify_id) }}
          label={`Play ${title}`}
        />
      ),
  };
}

/** What is said of a record with no tracks, with the job that would load them. */
function NoTracks({
  record,
  release,
}: {
  readonly record: EditionRecord;
  readonly release: Release;
}): ReactNode {
  const { url } = record;
  const artist = release.artists.find(({ id }) => id !== null);
  return (
    <div className={styles.record}>
      <p className={styles.note}>No tracks of it are stored.</p>
      {sourceOf(record.key) === 'bandcamp' && url !== null ? (
        <LoadLink
          className={styles.action}
          prefill={{
            goal: 'bandcamp_release',
            query: url,
            sources: ['bandcamp'],
            subjects: { bandcamp: { key: url, name: release.title, url } },
          }}
        >
          Load this release
        </LoadLink>
      ) : (
        artist !== undefined && (
          <AppLink to={`/artists/${String(artist.id)}`} className={styles.action}>
            Load it from the page of {artist.name}
          </AppLink>
        )
      )}
    </div>
  );
}

function SourceRecordOf({
  record,
  release,
}: {
  readonly record: EditionRecord;
  readonly release: Release;
}): ReactNode {
  const source = sourceOf(record.key);
  const name = sourceName(source);
  const request = playOfRecord(release.id, record);
  return (
    <section aria-label={`${name} ${record.key}`}>
      <div className={styles.record}>
        <h3>
          {record.url === null ? (
            name
          ) : (
            <a href={record.url} target="_blank" rel="noreferrer" className={styles.inline}>
              {name}
            </a>
          )}
        </h3>
        {request !== null && (
          <PlayButton request={request} label={`Play this edition, ${record.key}`}>
            Play this edition
          </PlayButton>
        )}
        <p className={styles.note}>
          {record.fetched_at === null
            ? 'Not fetched by itself: known from listings'
            : `${source === 'discogs' ? 'Discogs data of' : 'Fetched'} ${formatMoment(record.fetched_at)}`}
        </p>
      </div>
      {record.tracks.length === 0 ? (
        <NoTracks record={record} release={release} />
      ) : (
        <DataTable
          label={`Tracks of ${record.key}`}
          columns={request === null ? columns(release) : [playColumn(request), ...columns(release)]}
          rows={record.tracks}
          rowKey={(track) => track.position}
        />
      )}
      {record.credits.length > 0 && (
        <div className={styles.record}>
          <h4>Credits</h4>
          <ul className={styles.credits}>
            {record.credits.map((credit) => (
              <li key={`${credit.role} ${credit.name} ${credit.tracks}`}>
                <span className={styles.note}>{credit.role}</span> {credit.name}
                {credit.tracks !== '' && (
                  <span className={styles.note}> (tracks {credit.tracks})</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function Facts({ edition }: { readonly edition: Edition }): ReactNode {
  const { released, country, formats, barcode, labels, tags, buy_url } = edition;
  const facts: readonly (readonly [string, ReactNode])[] = [
    ['Released', released],
    ['Country', country],
    ['Format', formats.join(', ')],
    ['Barcode', barcode],
    [
      'Label',
      labels.length === 0
        ? null
        : labels.map((found, place) => (
            <Fragment key={`${found.source} ${found.label.name} ${found.catno}`}>
              {place > 0 && ', '}
              <EntryLink kind="label" id={found.label.id} className={styles.inline}>
                {found.label.name}
              </EntryLink>
              {found.catno !== '' && ` ${found.catno}`}
              <span className={styles.note}> ({sourceName(found.source)})</span>
            </Fragment>
          )),
    ],
    ['Tags', tags.join(', ')],
    [
      'Buy',
      buy_url === null ? null : (
        <a key="buy" href={buy_url} target="_blank" rel="noreferrer">
          At the source
        </a>
      ),
    ],
  ];
  return (
    <dl className={styles.list}>
      {facts.map(
        ([term, value]) =>
          value !== null &&
          value !== '' && (
            <Fragment key={term}>
              <dt>{term}</dt>
              <dd>{value}</dd>
            </Fragment>
          ),
      )}
    </dl>
  );
}

/** One edition, opened on demand: a much pressed album has a hundred. */
export function EditionItem({
  edition,
  release,
  opened,
}: {
  readonly edition: Edition;
  readonly release: Release;
  readonly opened: boolean;
}): ReactNode {
  const [open, setOpen] = useState(opened);
  return (
    <details
      className={styles.edition}
      open={open}
      onToggle={(event) => {
        setOpen(event.currentTarget.open);
      }}
    >
      <summary className={styles.summary}>
        <b>{edition.title}</b>
        <span className={styles.note}>
          {[
            edition.year,
            edition.country,
            edition.formats.join(', '),
            edition.sources.map(sourceName).join(', '),
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
      </summary>
      {open && (
        <>
          <div className={styles.about}>
            <Cover src={edition.cover_url} of={edition.title} />
            <div>
              <Facts edition={edition} />
              <DiscogsNote at={edition.discogs_fetched_at} />
            </div>
          </div>
          {edition.records.map((record) => (
            <SourceRecordOf key={record.key} record={record} release={release} />
          ))}
        </>
      )}
    </details>
  );
}
