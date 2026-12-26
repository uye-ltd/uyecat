import type { ReactNode } from 'react';

import { EntryList } from '@/widgets/entry-list';
import type { EntrySearch } from '@/widgets/entry-list';

/** All labels of the catalog against what each source has given of them. */
export function LabelsPage({
  search,
  onSearchChange,
}: {
  readonly search: EntrySearch;
  readonly onSearchChange: (next: EntrySearch) => void;
}): ReactNode {
  return <EntryList kind="label" search={search} onSearchChange={onSearchChange} />;
}
