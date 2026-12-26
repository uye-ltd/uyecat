import type { ReactNode } from 'react';

import { DiscogsNote, formerWords, libraryWords } from '@/entities/collection';
import type { EntryDetail, EntryKind } from '@/entities/collection';
import { formatMoment } from '@/shared/lib/time';
import { sourceName } from '@/shared/ui';

import { prefillOfAll } from '../model/prefill';

import { LoadLink } from './load-link';

import styles from './entry-record.module.css';

/** The name, the pages of the sources, what the library has of it and the way to load the rest. */
export function RecordHeader({
  kind,
  detail,
}: {
  readonly kind: EntryKind;
  readonly detail: EntryDetail;
}): ReactNode {
  const { entry, library, links, completeness, added_at } = detail;
  const pages = links.filter((link) => link.url !== null && link.status !== 'pending');
  const former = formerWords(library);
  const all = prefillOfAll(completeness);
  return (
    <div className={styles.header}>
      <p className={styles.kind}>{kind === 'artist' ? 'Artist' : 'Label'}</p>
      <h1>{entry.name}</h1>
      <DiscogsNote at={entry.discogs_fetched_at} />
      {pages.length > 0 && (
        <ul className={styles.pages} aria-label="Pages at the sources">
          {pages.map((link) => (
            <li key={link.key}>
              <a href={link.url ?? undefined} target="_blank" rel="noreferrer">
                {sourceName(link.key.split(':')[0] as (typeof entry.sources)[number])}
                {link.name !== '' && link.name !== entry.name ? `: ${link.name}` : ''}
              </a>
            </li>
          ))}
        </ul>
      )}
      <p>
        {libraryWords(library)}
        {former !== null && <span className={styles.note}> {former}.</span>}
      </p>
      <p className={styles.note}>In the catalog since {formatMoment(added_at)}</p>
      {all !== null && (
        <p>
          <LoadLink prefill={all} className={styles.action}>
            Load what is missing
          </LoadLink>
        </p>
      )}
    </div>
  );
}
