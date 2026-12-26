import type { ReactNode } from 'react';

import type { EntryDetail, ReleaseType } from '@/entities/collection';
import { formatCount } from '@/shared/lib/time';
import { Panel, Select } from '@/shared/ui';
import { EntryRecord } from '@/widgets/entry-record';
import { OwnData } from '@/widgets/own-data';
import { ReleaseList } from '@/widgets/release-list';

import { CollaboratorsPanel } from './collaborators-panel';

import styles from './artist-page.module.css';

const TYPES = [
  ['album', 'Albums'],
  ['ep', 'EPs'],
  ['single', 'Singles'],
  ['compilation', 'Compilations'],
  ['unknown', 'Other'],
] as const;

function Discography({
  id,
  detail,
  type,
  onTypeChange,
}: {
  readonly id: number;
  readonly detail: EntryDetail;
  readonly type: ReleaseType | undefined;
  readonly onTypeChange: (type: ReleaseType | undefined) => void;
}): ReactNode {
  const counts = detail.release_counts;
  const total = TYPES.reduce((sum, [key]) => sum + (counts[key] ?? 0), 0);
  return (
    <Panel title="Discography" aside={formatCount(total)}>
      <div className={styles.filter}>
        <Select
          label="Type"
          hideLabel
          value={type ?? 'all'}
          options={[
            { value: 'all', label: `All types (${formatCount(total)})` },
            ...TYPES.filter(([key]) => (counts[key] ?? 0) > 0 || key === type).map(
              ([key, label]) => ({
                value: key,
                label: `${label} (${formatCount(counts[key] ?? 0)})`,
              }),
            ),
          ]}
          onValueChange={(value) => {
            onTypeChange(value === 'all' ? undefined : value);
          }}
        />
      </div>
      <ReleaseList
        label="Releases of their own"
        query={{ artistId: id, role: 'main', ...(type === undefined ? {} : { type }) }}
        empty="No releases of their own are in the catalog."
      />
    </Panel>
  );
}

/** One artist: its releases, who it works with, the library, and what each source has given. */
export function ArtistPage({
  artistId,
  recordKey,
  type,
  onTypeChange,
  onRecordKey,
  onMoved,
}: {
  readonly artistId: number;
  readonly recordKey: string | undefined;
  readonly type: ReleaseType | undefined;
  readonly onTypeChange: (type: ReleaseType | undefined) => void;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
}): ReactNode {
  return (
    <EntryRecord
      kind="artist"
      id={artistId}
      recordKey={recordKey}
      onRecordKey={onRecordKey}
      onMoved={onMoved}
      own={<OwnData kind="artist" id={artistId} />}
    >
      {(detail) => (
        <>
          <Discography id={artistId} detail={detail} type={type} onTypeChange={onTypeChange} />
          {detail.appearances > 0 && (
            <Panel title="Appearances" aside={formatCount(detail.appearances)}>
              <ReleaseList
                label="Releases they appear on"
                query={{ artistId, role: 'appearance' }}
                empty="Heard on no other releases."
              />
            </Panel>
          )}
          <CollaboratorsPanel artistId={artistId} />
        </>
      )}
    </EntryRecord>
  );
}
