import type { Edition, EditionRecord } from '@/entities/collection';
import { albumContext, spotifyId, trackUri } from '@/entities/playback';
import type { PlayRequest } from '@/entities/playback';

/** How to play the album of a record; null for a record of another source. */
export function playOfRecord(releaseId: number, record: EditionRecord): PlayRequest | null {
  const id = spotifyId(record.key);
  if (id === null) {
    return null;
  }
  const pages = record.tracks.flatMap(({ spotify_id, track_id }) =>
    spotify_id === null || track_id === null
      ? []
      : [[trackUri(spotify_id), `/tracks/${String(track_id)}`] as const],
  );
  return {
    context: albumContext(id),
    page: `/releases/${String(releaseId)}`,
    trackPages: Object.fromEntries(pages),
  };
}

/** The release at Spotify, from the first edition it has there. */
export function playOfRelease(releaseId: number, editions: readonly Edition[]): PlayRequest | null {
  for (const record of editions.flatMap((edition) => edition.records)) {
    const found = playOfRecord(releaseId, record);
    if (found !== null) {
      return found;
    }
  }
  return null;
}

/** The Bandcamp page of the release, for one that Spotify does not have. */
export function bandcampUrl(editions: readonly Edition[]): string | null {
  const record = editions
    .flatMap((edition) => edition.records)
    .find(({ key, url }) => key.startsWith('bandcamp:') && url !== null);
  return record?.url ?? null;
}
