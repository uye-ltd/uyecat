import { useQuery } from '@tanstack/react-query';

import { collectionQueries, useCollectionRepository, useLasting } from '@/entities/collection';
import type { EntryDetail, EntryKind } from '@/entities/collection';

/** A record of the entry of its own kind that is not merely suggested. */
const lastingKey =
  (kind: EntryKind) =>
  ({ links }: EntryDetail) =>
    links.find((link) => link.kind === kind && link.status !== 'pending')?.key;

/** An artist or label by its id, followed to another one when a rebuild has retired it. */
export function useEntry({
  kind,
  id,
  recordKey,
  onRecordKey,
  onMoved,
}: {
  readonly kind: EntryKind;
  readonly id: number;
  readonly recordKey: string | undefined;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
}) {
  const entry = useQuery(collectionQueries.entry(useCollectionRepository(), kind, id));
  const lasting = useLasting({
    kind,
    id,
    query: entry,
    keyOf: lastingKey(kind),
    recordKey,
    onRecordKey,
    onMoved,
  });
  return { entry, ...lasting };
}
