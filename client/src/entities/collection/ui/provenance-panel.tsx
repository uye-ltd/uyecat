import type { ReactNode } from 'react';

import { formatMoment } from '@/shared/lib/time';
import { Panel, sourceName } from '@/shared/ui';
import type { Source } from '@/shared/ui';

import type { SourceRecord } from '../model/collection';
import { matchWords } from '../model/words';

import { RawRecordButton } from './raw-record';

import styles from './provenance-panel.module.css';

/** Why a record is part of its entry, in words. */
function why({ method, status, confidence }: SourceRecord): string {
  const words = matchWords(method);
  if (status === 'pending') {
    return `Suggested, not joined. ${words}, ${String(Math.round(confidence * 100))}% sure`;
  }
  return status === 'confirmed' ? `${words}, confirmed by you` : words;
}

function Runs({ tasks }: { readonly tasks: SourceRecord['tasks'] }): ReactNode {
  return (
    tasks.length > 0 && (
      <details>
        <summary>Runs that saw it</summary>
        <ul className={styles.runs}>
          {tasks.map((task) => (
            <li key={task.id}>
              {task.kind.replaceAll('_', ' ')}, {formatMoment(task.last_seen_at)}
            </li>
          ))}
        </ul>
      </details>
    )
  );
}

function Record({
  record,
  what,
  actions,
}: {
  readonly record: SourceRecord;
  readonly what: string | undefined;
  readonly actions: ReactNode;
}): ReactNode {
  const source = record.key.split(':')[0] as Source;
  const name = record.name === '' ? record.key : record.name;
  return (
    <li className={styles.record} aria-label={`${sourceName(source)} ${record.key}`}>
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
      {what !== undefined && <p className={styles.note}>{what}</p>}
      <p className={styles.note}>
        {why(record)}
        {record.matched !== null && `, with ${record.matched}`}
      </p>
      <p className={styles.note}>
        {record.fetched_at === null
          ? 'Not fetched by itself: known from releases'
          : `${source === 'discogs' ? 'Discogs data fetched' : 'Fetched'} ${formatMoment(record.fetched_at)}`}
        {record.first_seen_at !== null && `, first seen ${formatMoment(record.first_seen_at)}`}
      </p>
      <Runs tasks={record.tasks} />
      <div className={styles.actions}>
        <RawRecordButton kind={record.kind} recordKey={record.key} name={name} />
        {actions}
      </div>
    </li>
  );
}

/** Which record of which source an entry is made of, and when each was fetched. */
export function ProvenancePanel({
  records,
  title = 'Where the data comes from',
  describe,
  actions,
}: {
  readonly records: readonly SourceRecord[];
  readonly title?: string | undefined;
  /** Says what a record is, where the records of an entry are of several kinds. */
  readonly describe?: ((record: SourceRecord) => string) | undefined;
  /** What can be done about a record, beside reading it. */
  readonly actions?: ((record: SourceRecord) => ReactNode) | undefined;
}): ReactNode {
  return (
    <Panel title={title}>
      <ul className={styles.rows}>
        {records.map((record) => (
          <Record
            key={`${record.kind} ${record.key}`}
            record={record}
            what={describe?.(record)}
            actions={actions?.(record)}
          />
        ))}
      </ul>
    </Panel>
  );
}
