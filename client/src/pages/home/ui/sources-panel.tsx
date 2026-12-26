import type { ReactNode } from 'react';

import type { SourceState } from '@/entities/overview';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { DataTable, Panel, sourceName, Status } from '@/shared/ui';
import type { DataTableColumn, Tone } from '@/shared/ui';

/** Until when the source gets no requests: it has refused, or nothing else is left to run. */
function waitsUntil({ waiting, running, queued_steps }: SourceState): string | null {
  const idle = running === null && queued_steps === 0;
  const holding = waiting.filter((wait) => wait.reason === 'quota' || idle);
  // The last of them: until then not everything can be asked for.
  return (
    holding
      .map((wait) => wait.until)
      .sort()
      .at(-1) ?? null
  );
}

function readiness(state: SourceState): { tone: Tone; text: string } {
  const { configured, login } = state;
  if (!configured) {
    return { tone: 'muted', text: 'Not configured' };
  }
  if (login !== null && !login.logged_in) {
    return { tone: 'danger', text: 'Login needed' };
  }
  if (login !== null && login.missing_scopes.length > 0) {
    return { tone: 'warning', text: 'Login lacks permissions' };
  }
  const until = waitsUntil(state);
  return until === null
    ? { tone: 'ok', text: 'Ready' }
    : { tone: 'warning', text: `Waiting until ${formatMoment(until)}` };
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

/** The sources as a matrix. */
export function SourcesPanel({ sources }: { readonly sources: readonly SourceState[] }): ReactNode {
  return (
    <Panel title="Sources">
      <DataTable
        label="State of the sources"
        columns={COLUMNS}
        rows={sources}
        rowKey={({ source }) => source}
      />
    </Panel>
  );
}
