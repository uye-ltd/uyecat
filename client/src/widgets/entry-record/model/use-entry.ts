import { useQuery } from '@tanstack/react-query';
import { useEffect, useEffectEvent } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import type { EntryDetail, EntryKind } from '@/entities/collection';
import { isApiError } from '@/shared/api';

/** A record the entry is made of, to find it again by after a rebuild has given it another id. */
function lastingKey(kind: EntryKind, { links }: EntryDetail): string | undefined {
  return links.find((link) => link.kind === kind && link.status !== 'pending')?.key;
}

/**
 * An artist or label by its id. Ids can retire when the catalog is rebuilt and keys of source
 * records last, so the address keeps one and an old id is followed through it.
 */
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
  const repository = useCollectionRepository();
  const entry = useQuery(collectionQueries.entry(repository, kind, id));
  const gone = !Number.isInteger(id) || id < 1 || isApiError(entry.error, 404);
  const moved = useQuery({
    queryKey: ['collection', 'lookup', kind, recordKey],
    queryFn: () => repository.lookup(kind, recordKey ?? ''),
    enabled: gone && recordKey !== undefined,
    retry: false,
  });

  const keep = useEffectEvent((found: EntryDetail) => {
    const key = lastingKey(kind, found);
    if (recordKey === undefined && key !== undefined) {
      onRecordKey(key);
    }
  });
  const follow = useEffectEvent((next: number) => {
    if (next !== id) {
      onMoved(next);
    }
  });
  useEffect(() => {
    if (entry.data !== undefined) {
      keep(entry.data);
    }
  }, [entry.data]);
  useEffect(() => {
    if (gone && moved.data !== undefined) {
      follow(moved.data);
    }
  }, [gone, moved.data]);

  return { entry, gone, looking: gone && recordKey !== undefined && moved.isFetching };
}
