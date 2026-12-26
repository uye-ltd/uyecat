import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { Select } from '@/shared/ui';

import type { OwnSearch } from '../model/curation';
import { ownQueries } from '../model/queries';
import { useCurationRepository } from '../model/repository-context';

// Not a tag: those are stored without leading spaces. An empty value would read as no choice.
const ANY = ' any';

const SHOWN = [
  { value: ANY, label: 'All but hidden' },
  { value: 'favourite', label: 'Favourites' },
  { value: 'hidden', label: 'Hidden only' },
];

function shownOf({ favourite, hidden }: OwnSearch): string {
  if (hidden) {
    return 'hidden';
  }
  return favourite ? 'favourite' : ANY;
}

/** Filters of a list by what the user has said of its entries. */
export function OwnFilters({
  value,
  onChange,
}: {
  readonly value: OwnSearch;
  readonly onChange: (next: OwnSearch) => void;
}): ReactNode {
  const summary = useQuery(ownQueries.summary(useCurationRepository()));
  const tags = summary.data?.tags.map(({ tag }) => tag) ?? [];
  // A tag of the address stays selectable while the list is read, or when nothing has it.
  const listed = value.tag === undefined || tags.includes(value.tag) ? tags : [value.tag, ...tags];
  return (
    <>
      <Select
        label="Show"
        hideLabel
        value={shownOf(value)}
        options={SHOWN}
        onValueChange={(shown) => {
          onChange({
            tag: value.tag,
            favourite: shown === 'favourite' ? true : undefined,
            hidden: shown === 'hidden' ? true : undefined,
          });
        }}
      />
      <Select
        label="Tag"
        hideLabel
        value={value.tag ?? ANY}
        options={[
          { value: ANY, label: 'Any tag' },
          ...listed.map((tag) => ({ value: tag, label: tag })),
        ]}
        onValueChange={(tag) => {
          onChange({ ...value, tag: tag === ANY ? undefined : tag });
        }}
      />
    </>
  );
}
