import { sourceName } from '@/shared/ui';
import type { Source } from '@/shared/ui';

/** The name of the source a record key such as `discogs:123` is of. */
export const sourceOf = (key: string): string => sourceName(key.split(':')[0] as Source);
