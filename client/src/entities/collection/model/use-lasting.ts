import { useQuery } from '@tanstack/react-query';
import { useEffect, useEffectEvent } from 'react';

import { isApiError } from '@/shared/api';

import type { LookupKind } from './collection';
import { collectionQueries } from './queries';
import { useCollectionRepository } from './repository-context';

/**
 * Keeps the address of a page true. Ids of the catalog can retire when it is rebuilt and keys of
 * source records last, so the address keeps one and an old id is followed through it.
 */
export function useLasting<Data>({
  kind,
  id,
  query: { data, error },
  keyOf,
  recordKey,
  onRecordKey,
  onMoved,
}: {
  readonly kind: LookupKind;
  readonly id: number;
  readonly query: { readonly data: Data | undefined; readonly error: Error | null };
  /** A record the entry is made of, to find it again by. */
  readonly keyOf: (data: Data) => string | undefined;
  readonly recordKey: string | undefined;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
}): { readonly gone: boolean; readonly looking: boolean } {
  const repository = useCollectionRepository();
  const gone = !Number.isInteger(id) || id < 1 || isApiError(error, 404);
  const moved = useQuery({
    ...collectionQueries.lookup(repository, kind, recordKey ?? ''),
    enabled: gone && recordKey !== undefined,
  });

  const keep = useEffectEvent((found: Data) => {
    const key = keyOf(found);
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
    if (data !== undefined) {
      keep(data);
    }
  }, [data]);
  useEffect(() => {
    if (gone && moved.data !== undefined) {
      follow(moved.data);
    }
  }, [gone, moved.data]);

  return { gone, looking: gone && recordKey !== undefined && moved.isFetching };
}
