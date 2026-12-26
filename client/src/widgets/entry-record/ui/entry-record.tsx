import type { ReactNode } from 'react';

import type { EntryDetail, EntryKind } from '@/entities/collection';
import { AppLink } from '@/shared/lib/navigation';
import { EmptyState, QueryView, Spinner } from '@/shared/ui';

import { useEntry } from '../model/use-entry';

import { CompletenessPanel } from './completeness-panel';
import { RecordHeader } from './header';
import { ProvenancePanel } from './provenance-panel';

import styles from './entry-record.module.css';

const WORDS = { artist: 'artist', label: 'label' } as const;

/** Said on the page of an id the catalog does not have, or not any more. */
function Missing({ kind }: { readonly kind: EntryKind }): ReactNode {
  return (
    <>
      <h1>No such {WORDS[kind]}</h1>
      <EmptyState
        title={`This ${WORDS[kind]} is not in the catalog under this address`}
        action={
          <AppLink to="/search" className={styles.action}>
            Search the catalog
          </AppLink>
        }
      >
        A rebuild of the catalog can put two entries together or take one apart, and then an old
        address leads nowhere. Search for it by name.
      </EmptyState>
    </>
  );
}

/** The page of an artist or label around what only its kind has. */
export function EntryRecord({
  kind,
  id,
  recordKey,
  onRecordKey,
  onMoved,
  children,
}: {
  readonly kind: EntryKind;
  readonly id: number;
  /** A record of the entry, kept in the address. */
  readonly recordKey: string | undefined;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
  readonly children: (detail: EntryDetail) => ReactNode;
}): ReactNode {
  const { entry, gone, looking } = useEntry({ kind, id, recordKey, onRecordKey, onMoved });
  if (looking) {
    return <Spinner label={`Looking for the ${WORDS[kind]}`} />;
  }
  if (gone) {
    return <Missing kind={kind} />;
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
