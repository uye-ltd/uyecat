import type { ReactNode } from 'react';

import { MissingRecord, ProvenancePanel } from '@/entities/collection';
import type { EntryDetail, EntryKind } from '@/entities/collection';
import { QueryView, Spinner } from '@/shared/ui';

import { useEntry } from '../model/use-entry';

import { CompletenessPanel } from './completeness-panel';
import { RecordHeader } from './header';

import styles from './entry-record.module.css';

const WORDS = { artist: 'artist', label: 'label' } as const;

/** The page of an artist or label around what only its kind has. */
export function EntryRecord({
  kind,
  id,
  recordKey,
  onRecordKey,
  onMoved,
  own,
  children,
}: {
  readonly kind: EntryKind;
  readonly id: number;
  /** A record of the entry, kept in the address. */
  readonly recordKey: string | undefined;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
  /** What the user says of the entry, shown under its name. */
  readonly own: ReactNode;
  readonly children: (detail: EntryDetail) => ReactNode;
}): ReactNode {
  const { entry, gone, looking } = useEntry({ kind, id, recordKey, onRecordKey, onMoved });
  if (looking) {
    return <Spinner label={`Looking for the ${WORDS[kind]}`} />;
  }
  if (gone) {
    return <MissingRecord what={WORDS[kind]} />;
  }
  return (
    <QueryView
      query={entry}
      loading={`Loading the ${WORDS[kind]}`}
      failure={`Could not load the ${WORDS[kind]}`}
    >
      {(detail) => (
        <>
          <RecordHeader kind={kind} detail={detail} />
          {own}
          <div className={styles.grid}>
            <div className={styles.column}>{children(detail)}</div>
            <div className={styles.column}>
              <CompletenessPanel completeness={detail.completeness} />
              <ProvenancePanel records={detail.links} />
            </div>
          </div>
        </>
      )}
    </QueryView>
  );
}
