import type { ReactNode } from 'react';

import type { CatalogBuild } from '@/entities/overview';
import { formatMoment } from '@/shared/lib/time';
import { Panel, Status } from '@/shared/ui';
import type { Tone } from '@/shared/ui';

import styles from './catalog-panel.module.css';

function state(build: CatalogBuild): { tone: Tone; text: string } {
  if (build.running_since !== null) {
    return { tone: 'ok', text: `Building since ${formatMoment(build.running_since)}` };
  }
  if (build.error !== null) {
    return { tone: 'danger', text: 'The last build failed' };
  }
  if (build.requested_at !== null) {
    return { tone: 'warning', text: 'A build is requested' };
  }
  if (build.due) {
    return { tone: 'warning', text: 'Behind the stored data' };
  }
  return build.built_at === null
    ? { tone: 'muted', text: 'Nothing to build yet' }
    : { tone: 'ok', text: 'Up to date' };
}

/** When the catalog was built and whether it is behind what the scans stored. */
export function CatalogPanel({ build }: { readonly build: CatalogBuild }): ReactNode {
  const { tone, text } = state(build);
  return (
    <Panel title="Catalog">
      <dl className={styles.list}>
        <dt>Built</dt>
        <dd>{build.built_at === null ? 'never' : formatMoment(build.built_at)}</dd>
        <dt>State</dt>
        <dd>
          <Status tone={tone}>{text}</Status>
        </dd>
        {build.next_at !== null && build.due && build.running_since === null && (
          <>
            <dt>Next by itself</dt>
            <dd>not before {formatMoment(build.next_at)}</dd>
          </>
        )}
        {build.error !== null && (
          <>
            <dt>Error</dt>
            <dd>{build.error}</dd>
          </>
        )}
      </dl>
    </Panel>
  );
}
