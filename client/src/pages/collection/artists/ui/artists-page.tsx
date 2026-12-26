import type { ReactNode } from 'react';

import { EntryList } from '@/widgets/entry-list';
import type { EntrySearch } from '@/widgets/entry-list';

/** All artists of the catalog against what each source has given of them. */
export function ArtistsPage({
  search,
  onSearchChange,
}: {
  readonly search: EntrySearch;
  readonly onSearchChange: (next: EntrySearch) => void;
}): ReactNode {
  return <EntryList kind="artist" search={search} onSearchChange={onSearchChange} />;
}
