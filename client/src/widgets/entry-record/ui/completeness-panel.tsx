import type { ReactNode } from 'react';

import { LoadLink } from '@/entities/collection';
import type { Completeness } from '@/entities/collection';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Panel, sourceName, Status } from '@/shared/ui';
import type { Tone } from '@/shared/ui';

import styles from './entry-record.module.css';

const STATES: Readonly<
  Record<Completeness['state'], { readonly tone: Tone; readonly text: string }>
> = {
  complete: { tone: 'ok', text: 'Complete' },
  partial: { tone: 'warning', text: 'Partly collected' },
  not_collected: { tone: 'muted', text: 'Not collected' },
  unlinked: { tone: 'muted', text: 'Not linked' },
  unknown: { tone: 'muted', text: 'Nothing records whether it is complete' },
};

const releases = (count: number) => `${formatCount(count)} ${count === 1 ? 'release' : 'releases'}`;

/** Nothing was collected of it, but other jobs brought releases the source has a record of. */
const onlyKnown = ({ releases_stored, releases_listed, releases_known }: Completeness) =>
  releases_listed === null && (releases_stored ?? 0) === 0 && releases_known > 0;

function counts(found: Completeness): string {
  const { releases_stored, releases_listed, releases_missing, releases_known } = found;
  if (onlyKnown(found)) {
    return `${releases(releases_known)} known from other releases`;
  }
  if (releases_listed !== null) {
    const got = releases_listed - (releases_missing ?? 0);
    return `${formatCount(got)} of ${releases(releases_listed)} listed`;
  }
  return releases_stored === null ? '' : `${releases(releases_stored)} stored`;
}

const action = (state: Completeness['state']) => (state === 'partial' ? 'Load the rest' : 'Load');

/** How much each source has given, with the job that would load the rest of it. */
export function CompletenessPanel({
  completeness,
}: {
  readonly completeness: readonly Completeness[];
}): ReactNode {
  return (
    <Panel title="Completeness">
      <ul className={styles.rows}>
        {completeness.map((found) => {
          const { tone, text } =
            found.state === 'not_collected' && onlyKnown(found)
              ? { tone: STATES.not_collected.tone, text: 'Not collected in full' }
              : STATES[found.state];
          const name = sourceName(found.source);
          return (
            <li key={`${found.source} ${found.key ?? ''}`} className={styles.row} aria-label={name}>
              <b>{name}</b>
              <span>
                <Status tone={tone}>{text}</Status>
                <span className={styles.note}>{counts(found)}</span>
                {found.collected_at !== null && (
                  <span className={styles.note}>collected {formatMoment(found.collected_at)}</span>
                )}
              </span>
              {found.job !== null && (
                <LoadLink
                  prefill={found.job}
                  label={`${action(found.state)} from ${name}`}
                  className={styles.action}
                >
                  {action(found.state)}
                </LoadLink>
              )}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
