import type { ReactNode } from 'react';

import type { SourceState, SourceWait } from '@/entities/overview';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Panel, sourceName, Status, TickMeter } from '@/shared/ui';

import styles from './quotas-panel.module.css';

const WAITS: Readonly<Record<SourceWait['reason'], string>> = {
  quota: 'Refused by the source',
  daily_ceiling: 'Daily ceiling reached',
  retry: 'Failed for now',
};

function Quota({ state }: { readonly state: SourceState }): ReactNode {
  const { source, requests_24h, large_requests_24h, daily_ceiling, waiting } = state;
  return (
    <li className={styles.quota}>
      <p className={styles.line}>
        <b>{sourceName(source)}</b>
        <span className={styles.number}>{formatCount(requests_24h)} requests</span>
      </p>
      {daily_ceiling !== null && (
        <>
          <TickMeter value={large_requests_24h} max={daily_ceiling} />
          <p className={styles.note}>
            Large jobs: {formatCount(large_requests_24h)} of your ceiling of{' '}
            {formatCount(daily_ceiling)}.
          </p>
        </>
      )}
      {waiting.map((wait) => (
        <p key={`${wait.reason} ${wait.endpoint}`}>
          <Status tone={wait.reason === 'quota' ? 'danger' : 'warning'}>
            {WAITS[wait.reason]}
            {wait.endpoint === '' ? '' : ` (${wait.endpoint})`}. Continues{' '}
            {formatMoment(wait.until)}.
          </Status>
        </p>
      ))}
      {daily_ceiling === null && waiting.length === 0 && (
        <p className={styles.note}>No daily ceiling set.</p>
      )}
    </li>
  );
}

/** What each source was asked for: no source tells its limit, so only the spend is shown. */
export function QuotasPanel({ sources }: { readonly sources: readonly SourceState[] }): ReactNode {
  return (
    <Panel title="Quotas" aside="rolling 24 hours">
      <ul className={styles.list}>
        {sources.map((state) => (
          <Quota key={state.source} state={state} />
        ))}
      </ul>
    </Panel>
  );
}
