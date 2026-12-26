import type { ReactNode } from 'react';

import type { Overview, SourceState } from '@/entities/overview';
import { formatCount } from '@/shared/lib/time';
import { DataTable, Panel, sourceName, Status } from '@/shared/ui';
import type { DataTableColumn, Tone } from '@/shared/ui';

function readiness({ configured, login }: SourceState): { tone: Tone; text: string } {
  if (!configured) {
    return { tone: 'muted', text: 'Not configured' };
  }
  if (login !== null && !login.logged_in) {
    return { tone: 'danger', text: 'Login needed' };
  }
  if (login !== null && login.missing_scopes.length > 0) {
    return { tone: 'warning', text: 'Login lacks permissions' };
  }
  return { tone: 'ok', text: 'Ready' };
}

function running({ running: step }: SourceState): string {
  if (step === null) {
    return 'Idle';
  }
  const done = formatCount(step.done);
  return step.total === null
    ? `${done} ${step.unit}`
    : `${done} of ${formatCount(step.total)} ${step.unit}`;
}

const COLUMNS: readonly DataTableColumn<SourceState>[] = [
  { id: 'source', header: 'Source', cell: ({ source }) => <b>{sourceName(source)}</b> },
  {
    id: 'state',
    header: 'State',
    cell: (state) => {
      const { tone, text } = readiness(state);
      return <Status tone={tone}>{text}</Status>;
    },
  },
  { id: 'running', header: 'Running now', cell: running },
  {
    id: 'queued',
    header: 'Queued steps',
    numeric: true,
    cell: ({ queued_steps }) => formatCount(queued_steps),
  },
];

/** The sources as a matrix, with the size of the queue in the heading. */
export function SourcesPanel({
  sources,
  counts,
}: {
  readonly sources: readonly SourceState[];
  readonly counts: Overview['counts'];
}): ReactNode {
  const parts = [
    `${formatCount(counts.running)} running`,
    `${formatCount(counts.queued)} queued`,
    ...(counts.waiting > 0 ? [`${formatCount(counts.waiting)} waiting`] : []),
    ...(counts.paused > 0 ? [`${formatCount(counts.paused)} paused`] : []),
  ];
  return (
    <Panel title="Sources" aside={`Jobs: ${parts.join(', ')}`}>
      <DataTable
        label="State of the sources"
        columns={COLUMNS}
        rows={sources}
        rowKey={({ source }) => source}
      />
    </Panel>
  );
}
