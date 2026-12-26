import type { ReactNode } from 'react';

import type { Attention } from '@/entities/overview';
import { formatCount } from '@/shared/lib/time';
import { Panel, sourceName } from '@/shared/ui';

import styles from './attention-panel.module.css';

const KINDS: Readonly<Record<Attention['kind'], string>> = {
  failed_job: 'A job failed',
  login_required: 'Login needed',
  build_failed: 'The catalog build failed',
};

function heading({ kind, name, source }: Attention): string {
  const about = [name, source === null ? null : sourceName(source)].filter(Boolean);
  return about.length === 0 ? KINDS[kind] : `${KINDS[kind]}: ${about.join(', ')}`;
}

/** What waits for the user. */
export function AttentionPanel({ items }: { readonly items: readonly Attention[] }): ReactNode {
  return (
    <Panel title="Needs attention" aside={formatCount(items.length)}>
      {items.length === 0 ? (
        <p className={styles.empty}>Nothing needs you.</p>
      ) : (
        <ul className={styles.list}>
          {items.map((item) => (
            <li key={`${item.kind} ${item.job_id ?? item.source ?? ''}`} className={styles.item}>
              <span className={styles.glyph} data-kind={item.kind} aria-hidden="true">
                {item.kind === 'failed_job' ? '▲' : '✕'}
              </span>
              <p>
                <b>{heading(item)}</b>
                <br />
                {item.message}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
