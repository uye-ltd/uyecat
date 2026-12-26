import type { ReactNode } from 'react';

import { Panel } from '@/shared/ui';
import { EntryRecord } from '@/widgets/entry-record';
import { OwnData } from '@/widgets/own-data';
import { ReleaseList } from '@/widgets/release-list';

import { LabelArtistsPanel } from './label-artists-panel';

/** One label: its releases, its artists, the library, and what each source has given. */
export function LabelPage({
  labelId,
  recordKey,
  onRecordKey,
  onMoved,
}: {
  readonly labelId: number;
  readonly recordKey: string | undefined;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
}): ReactNode {
  return (
    <EntryRecord
      kind="label"
      id={labelId}
      recordKey={recordKey}
      onRecordKey={onRecordKey}
      onMoved={onMoved}
      own={<OwnData kind="label" id={labelId} />}
    >
      {() => (
        <>
          <Panel title="Releases">
            <ReleaseList
              label="Releases on the label"
              query={{ labelId }}
              empty="No releases of this label are in the catalog."
            />
          </Panel>
          <LabelArtistsPanel labelId={labelId} />
        </>
      )}
    </EntryRecord>
  );
}
