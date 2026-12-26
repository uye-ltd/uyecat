import {
  artistsCollaborators,
  artistsList,
  artistsShow,
  isApiError,
  labelsArtists,
  labelsList,
  labelsShow,
  recordsEntry,
  recordsRaw,
  releasesList,
  releasesShow,
  searchFind,
  statisticsShow,
  tracksList,
  tracksShow,
} from '@/shared/api';
import type { ApiClient } from '@/shared/api';

import type { CollectionRepository, ReleaseQuery } from '../model/collection';

const PAGE = 50;

/** A cursor as a query takes it: left out for the first page. */
const after = (cursor: string | null) => (cursor === null ? {} : { cursor });

/** The parameters given, without those that are not. */
const given = <Params extends object>(params: Params) =>
  Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined)) as {
    [Key in keyof Params]?: Exclude<Params[Key], undefined>;
  };

function releaseParams(query: ReleaseQuery) {
  const { artistId, labelId, savedBefore, yearFrom, yearTo, sort = 'year', ...same } = query;
  return {
    sort,
    limit: PAGE,
    ...given({
      ...same,
      artist_id: artistId,
      label_id: labelId,
      saved_before: savedBefore,
      year_from: yearFrom,
      year_to: yearTo,
    }),
  };
}

/** Collection repository backed by `/api/v1`: artists, labels, releases, tracks, records, search and statistics. */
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
    releases: async (query, cursor) =>
      (await releasesList({ ...options, query: { ...releaseParams(query), ...after(cursor) } }))
        .data,
    release: async (id) => (await releasesShow({ ...options, path: { group_id: id } })).data,
    tracks: async (q, cursor) =>
      (
        await tracksList({
          ...options,
          query: { limit: PAGE, ...(q === undefined ? {} : { q }), ...after(cursor) },
        })
      ).data,
    track: async (id) => (await tracksShow({ ...options, path: { track_id: id } })).data,
    // With nothing stored of a record the API answers 404; to the interface that is an empty list.
    raw: async (kind, key) => {
      try {
        return (await recordsRaw({ ...options, query: { kind, key } })).data.items;
      } catch (error) {
        if (isApiError(error, 404)) {
          return [];
        }
        throw error;
      }
    },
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
