import { queryOptions } from '@tanstack/react-query';
import type { QueryClient } from '@tanstack/react-query';

import type { Own, Subject } from './curation';
import type { CurationRepository } from './repository';

export const ownQueries = {
  summary: (repository: CurationRepository) =>
    queryOptions({
      queryKey: ['curation', 'summary'],
      queryFn: () => repository.summary(),
    }),
  show: (repository: CurationRepository, { kind, id }: Subject) =>
    queryOptions({
      queryKey: ['curation', 'entry', kind, id],
      queryFn: () => repository.show({ kind, id }),
    }),
};

/**
 * Takes in the answer to a change: the entry shows it at once, and every list, search and count
 * that may show the entry is read again.
 */
export async function ownChanged(
  client: QueryClient,
  repository: CurationRepository,
  subject: Subject,
  own: Own,
): Promise<void> {
  client.setQueryData(ownQueries.show(repository, subject).queryKey, own);
  await Promise.all([
    client.invalidateQueries({ queryKey: ownQueries.summary(repository).queryKey }),
    // The collection entity reads these; their entries carry the marks.
    client.invalidateQueries({ queryKey: ['collection'] }),
  ]);
}
