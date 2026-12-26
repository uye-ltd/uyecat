import type { ReactNode } from 'react';

import type { EntryKind } from '@/entities/collection';
import { OwnFilters, parseOwnSearch } from '@/entities/curation';
import { SearchField, Select, sourceName } from '@/shared/ui';

import { libraryChoices, SORTS, SOURCES } from '../model/search';
import type { EntrySearch } from '../model/search';

import styles from './entry-list.module.css';

const LIBRARY_WORDS = {
  saved: 'In my library',
  followed: 'Followed',
  former: 'Was in my library',
} as const;

const COMPLETENESS = [
  { value: 'any', label: 'Any completeness' },
  { value: 'all', label: 'Fully collected' },
  { value: 'some', label: 'Partly collected' },
  { value: 'none', label: 'Not collected' },
] as const;

const SORT_WORDS = { name: 'By name', releases: 'Most releases', added: 'Recently added' } as const;

const any = <Value extends string>(value: Value | 'any') => (value === 'any' ? undefined : value);

/** Search, filters and order of a list of artists or labels. */
export function Filters({
  kind,
  search,
  onChange,
}: {
  readonly kind: EntryKind;
  readonly search: EntrySearch;
  readonly onChange: (next: EntrySearch) => void;
}): ReactNode {
  const change = (patch: {
    [Key in keyof EntrySearch]?: EntrySearch[Key] | undefined;
  }): void => {
    const next = Object.entries<string | true | undefined>({ ...search, ...patch }).filter(
      ([, value]) => value !== undefined,
    );
    onChange(Object.fromEntries(next));
  };
  return (
    <div className={styles.filters}>
      <SearchField
        label={kind === 'artist' ? 'Search artists' : 'Search labels'}
        value={search.q ?? ''}
        onSearch={(q) => {
          change({ q });
        }}
      />
      <Select
        label="Source"
        hideLabel
        value={search.source ?? 'any'}
        options={[
          { value: 'any', label: 'Any source' },
          ...SOURCES.map((source) => ({ value: source, label: sourceName(source) })),
        ]}
        onValueChange={(value) => {
          change({ source: any(value) });
        }}
      />
      <Select
        label="Completeness"
        hideLabel
        value={search.collected ?? 'any'}
        options={COMPLETENESS}
        onValueChange={(value) => {
          change({ collected: any(value) });
        }}
      />
      <Select
        label="Library"
        hideLabel
        value={search.library ?? 'any'}
        options={[
          { value: 'any', label: 'Whole catalog' },
          ...libraryChoices(kind).map((value) => ({ value, label: LIBRARY_WORDS[value] })),
        ]}
        onValueChange={(value) => {
          change({ library: any(value) });
        }}
      />
      <OwnFilters value={parseOwnSearch({ ...search })} onChange={change} />
      <Select
        label="Order"
        hideLabel
        value={search.sort ?? 'name'}
        options={SORTS.map((value) => ({ value, label: SORT_WORDS[value] }))}
        onValueChange={(value) => {
          change({ sort: value === 'name' ? undefined : value });
        }}
      />
      <p className={styles.legend} aria-hidden="true">
        ● complete ◐ partial ○ not loaded
      </p>
    </div>
  );
}
