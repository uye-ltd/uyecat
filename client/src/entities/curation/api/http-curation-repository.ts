import {
  curationAddTag,
  curationChange,
  curationRemoveTag,
  curationShow,
  curationSummary,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { Subject } from '../model/curation';
import type { CurationRepository } from '../model/repository';

/** Curation repository backed by `/api/v1/curation`. */
export function createHttpCurationRepository(client: ApiClient): CurationRepository {
  const options = { client, throwOnError: true } as const;
  const path = ({ kind, id }: Subject) => ({ kind, entry_id: id });
  return {
    summary: async () => (await curationSummary(options)).data,
    show: async (subject) => (await curationShow({ ...options, path: path(subject) })).data,
    change: async (subject, change) =>
      (await curationChange({ ...options, path: path(subject), body: change })).data,
    addTag: async (subject, tag) =>
      (await curationAddTag({ ...options, path: path(subject), body: { tag } })).data,
    removeTag: async (subject, tag) =>
      (await curationRemoveTag({ ...options, path: path(subject), query: { tag } })).data,
  };
}
