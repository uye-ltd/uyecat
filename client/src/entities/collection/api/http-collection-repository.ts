import {
  artistsCollaborators,
  artistsList,
  artistsShow,
  labelsArtists,
  labelsList,
  labelsShow,
  recordsEntry,
  releasesList,
  searchFind,
  statisticsShow,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { CollectionRepository } from '../model/collection';

const PAGE = 50;

/** A cursor as a query takes it: left out for the first page. */
const after = (cursor: string | null) => (cursor === null ? {} : { cursor });

/** Collection repository backed by `/api/v1`: artists, labels, releases, search and statistics. */
export function createHttpCollectionRepository(client: ApiClient): CollectionRepository {
  const options = { client, throwOnError: true } as const;
  return {
    size: async () => (await statisticsShow(options)).data,
    recentReleases: async (limit) =>
      (await releasesList({ ...options, query: { sort: 'added', limit } })).data.items,
    entries: async (kind, query, cursor) => {
      const list = kind === 'artist' ? artistsList : labelsList;
      const { q, source, library, collected, sort } = query;
      return (
        await list({
          ...options,
          query: {
            sort,
            limit: PAGE,
            ...(q === undefined ? {} : { q }),
            ...(source === undefined ? {} : { source }),
            ...(library === undefined ? {} : { library }),
            ...(collected === undefined ? {} : { collected }),
            ...after(cursor),
          },
        })
      ).data;
    },
    entry: async (kind, id) =>
      kind === 'artist'
        ? (await artistsShow({ ...options, path: { artist_id: id } })).data
        : (await labelsShow({ ...options, path: { label_id: id } })).data,
    releases: async ({ artistId, labelId, role, type }, cursor) =>
      (
        await releasesList({
          ...options,
          query: {
            sort: 'year',
            limit: PAGE,
            ...(artistId === undefined ? {} : { artist_id: artistId }),
            ...(labelId === undefined ? {} : { label_id: labelId }),
            ...(role === undefined ? {} : { role }),
            ...(type === undefined ? {} : { type }),
            ...after(cursor),
          },
        })
      ).data,
    collaborators: async (artistId, cursor) =>
      (
        await artistsCollaborators({
          ...options,
          path: { artist_id: artistId },
          query: after(cursor),
        })
      ).data,
    labelArtists: async (labelId, cursor) =>
      (await labelsArtists({ ...options, path: { label_id: labelId }, query: after(cursor) })).data,
    search: async (q, limit) => (await searchFind({ ...options, query: { q, limit } })).data,
    lookup: async (kind, key) => (await recordsEntry({ ...options, query: { kind, key } })).data.id,
  };
}
