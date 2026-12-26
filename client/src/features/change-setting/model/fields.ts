import type { SettingName } from '@/entities/scan-setting';

export interface SettingField {
  readonly name: SettingName;
  readonly label: string;
  readonly meaning: string;
  /** An empty value lifts the limit. */
  readonly optional?: boolean;
}

/** The scan settings in the order they are shown, in words. */
export const SETTING_FIELDS: readonly SettingField[] = [
  {
    name: 'spotify_daily_ceiling',
    label: 'Spotify: daily ceiling',
    meaning:
      'Requests large jobs may send in any 24 hours. Spotify does not tell how much it allows: this is your own brake. Refusals on record came after about 3,400 and 5,500 requests. Empty means no limit.',
    optional: true,
  },
  {
    name: 'discogs_daily_ceiling',
    label: 'Discogs: daily ceiling',
    meaning: 'Discogs limits the rate, not the day. Empty means no limit.',
    optional: true,
  },
  {
    name: 'bandcamp_daily_ceiling',
    label: 'Bandcamp: daily ceiling',
    meaning: 'Bandcamp is read slowly anyway. Empty means no limit.',
    optional: true,
  },
  {
    name: 'large_job_requests',
    label: 'Large step, in requests',
    meaning:
      'A step that takes more requests than this is large: smaller ones go first, and it counts towards the daily ceiling.',
  },
  {
    name: 'slice_requests',
    label: 'Requests per turn',
    meaning: 'A step sends so many requests before others get a turn.',
  },
  {
    name: 'stale_after_days',
    label: 'Ask about an artist again after, in days',
    meaning:
      'When a list of artists is collected, those walked in the last days are passed over. 0 asks about all.',
  },
  {
    name: 'catalog_max_age_hours',
    label: 'Oldest catalog, in hours',
    meaning: 'While jobs run, the catalog is still rebuilt at least this often.',
  },
];
