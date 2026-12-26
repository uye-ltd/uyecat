import type { ReactNode } from 'react';

import type { SourceRecord } from '@/entities/collection';
import { formatMoment } from '@/shared/lib/time';
import { Panel, sourceName } from '@/shared/ui';
import type { Source } from '@/shared/ui';

import styles from './entry-record.module.css';

const METHODS: Readonly<Record<string, string>> = {
  origin: 'The entry started from it',
  decision: 'Joined by your decision',
  barcode: 'Matched by barcode',
  shared_release: 'Matched by a shared release',
  shared_titles: 'Matched by shared titles',
  artist_title_year: 'Matched by artist, title and year',
  name: 'Matched by name',
  isrc: 'Matched by ISRC',
  artist_title_duration: 'Matched by artist, title and length',
};

function why({ method, status, confidence }: SourceRecord): string {
  const words = METHODS[method] ?? `Matched by ${method.replaceAll('_', ' ')}`;
  if (status === 'pending') {
    return `Suggested, not joined. ${words}, ${String(Math.round(confidence * 100))}% sure`;
  }
  return status === 'confirmed' ? `${words}, confirmed by you` : words;
}

function Record({ record }: { readonly record: SourceRecord }): ReactNode {
  const source = record.key.split(':')[0] as Source;
  const name = record.name === '' ? record.key : record.name;
  return (
    <li className={styles.record}>
      <p>
        <b>{sourceName(source)}</b>{' '}
        {record.url === null ? (
          name
        ) : (
          <a href={record.url} target="_blank" rel="noreferrer">
            {name}
          </a>
        )}
      </p>
      <p className={styles.note}>{why(record)}</p>
      <p className={styles.note}>
        {record.fetched_at === null
          ? 'Not fetched by itself: known from releases'
          : `Fetched ${formatMoment(record.fetched_at)}`}
        {record.first_seen_at !== null && `, first seen ${formatMoment(record.first_seen_at)}`}
      </p>
      {record.tasks.length > 0 && (
        <details>
          <summary>Runs that saw it</summary>
          <ul className={styles.runs}>
            {record.tasks.map((task) => (
              <li key={task.id}>
                {task.kind.replaceAll('_', ' ')}, {formatMoment(task.last_seen_at)}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

/** Which record of which source the entry is made of, and when each was fetched. */
export function ProvenancePanel({
  records,
}: {
  readonly records: readonly SourceRecord[];
}): ReactNode {
  return (
    <Panel title="Where the data comes from">
      <ul className={styles.rows}>
        {records.map((record) => (
          <Record key={`${record.kind} ${record.key}`} record={record} />
        ))}
      </ul>
    </Panel>
  );
}
