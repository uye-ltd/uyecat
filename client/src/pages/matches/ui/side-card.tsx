import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { DiscogsNote, EntryLink, RELEASE_TYPES, ReleaseLink } from '@/entities/collection';
import { matchQueries, useMatchRepository } from '@/entities/match';
import type { MatchKind, SideDetail, Suggestion } from '@/entities/match';
import { formatCount, formatLength } from '@/shared/lib/time';
import { QueryView } from '@/shared/ui';

import { sourceOf } from '../model/source';

import styles from './matches-page.module.css';

export type Side = Suggestion['first'];

function Fact({
  term,
  children,
}: {
  readonly term: string;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <div className={styles.fact}>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function ListFact({
  term,
  found,
}: {
  readonly term: string;
  readonly found: readonly string[];
}): ReactNode {
  return found.length === 0 ? null : <Fact term={term}>{found.join(', ')}</Fact>;
}

function Sample({ sample }: { readonly sample: SideDetail['sample'] }): ReactNode {
  return (
    <ul className={styles.list} aria-label="Latest releases">
      {sample.map((release) => (
        <li key={release.id}>
          <ReleaseLink id={release.id}>{release.title}</ReleaseLink>{' '}
          <span className={styles.note}>
            {[release.year, RELEASE_TYPES[release.type], release.artists]
              .filter(Boolean)
              .join(' · ')}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Tracks({ tracks }: { readonly tracks: SideDetail['tracks'] }): ReactNode {
  return (
    <ol className={styles.list} aria-label="Tracks">
      {tracks.map((track) => (
        <li key={`${track.number} ${track.title}`}>
          <span className={styles.note}>{track.number}</span> {track.title}{' '}
          <span className={styles.note}>{formatLength(track.duration_ms)}</span>
        </li>
      ))}
    </ol>
  );
}

function Entry({
  kind,
  detail,
}: {
  readonly kind: MatchKind;
  readonly detail: SideDetail;
}): ReactNode {
  // An edition has no page of its own.
  if (kind === 'release') {
    return null;
  }
  return (
    <p>
      {kind === 'group' ? (
        <ReleaseLink id={detail.entry_id}>Open in the catalog</ReleaseLink>
      ) : (
        <EntryLink kind={kind} id={detail.entry_id}>
          Open in the catalog
        </EntryLink>
      )}
    </p>
  );
}

function Detail({
  kind,
  detail,
}: {
  readonly kind: MatchKind;
  readonly detail: SideDetail;
}): ReactNode {
  const release = kind === 'group' || kind === 'release';
  return (
    <>
      <dl className={styles.facts}>
        {detail.type !== null && <Fact term="Type">{RELEASE_TYPES[detail.type]}</Fact>}
        {!release && <Fact term="Releases">{formatCount(detail.releases)}</Fact>}
        {kind === 'group' && <Fact term="Editions">{formatCount(detail.editions)}</Fact>}
        <ListFact term="Artists" found={detail.artists} />
        <ListFact term="Labels" found={detail.labels} />
        <ListFact term="Countries" found={detail.countries} />
        <ListFact term="Formats" found={detail.formats} />
        <ListFact term="Barcodes" found={detail.barcodes} />
      </dl>
      {detail.sample.length > 0 && <Sample sample={detail.sample} />}
      {detail.tracks.length > 0 && <Tracks tracks={detail.tracks} />}
      <Entry kind={kind} detail={detail} />
    </>
  );
}

/** One of the two records, with what helps to tell whether they are the same. */
export function SideCard({
  kind,
  side,
  label,
}: {
  readonly kind: MatchKind;
  readonly side: Side;
  /** "First record" or "Second record". */
  readonly label: string;
}): ReactNode {
  const detail = useQuery(matchQueries.side(useMatchRepository(), kind, side.key));
  const source = sourceOf(side.key);
  return (
    <section className={styles.side} aria-label={`${label}, ${source}`}>
      <p className={styles.source}>
        <b>{source}</b>{' '}
        {side.url === null ? (
          <span className={styles.note}>{side.key}</span>
        ) : (
          <a href={side.url} target="_blank" rel="noreferrer">
            {side.key}
          </a>
        )}
      </p>
      <h2 className={styles.name}>{side.name ?? 'Not stored'}</h2>
      <p className={styles.note}>{[side.artists, side.year].filter(Boolean).join(' · ')}</p>
      <DiscogsNote at={side.fetched_at} />
      <QueryView
        query={detail}
        loading="Loading what is known of it"
        failure="Could not load what is known of it"
      >
        {(found) => <Detail kind={kind} detail={found} />}
      </QueryView>
    </section>
  );
}
