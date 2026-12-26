import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import type { EntryKind } from '@/entities/collection';
import { Select, sourceName, TextField } from '@/shared/ui';

import { libraryChoices, SORTS, SOURCES } from '../model/search';
import type { EntrySearch } from '../model/search';

import styles from './entry-list.module.css';

// Long enough that a typed name is asked for once.
const PAUSE_MS = 300;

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

/** The search box: what is typed reaches the address a moment after the typing stops. */
function Search({
  label,
  value,
  onSearch,
}: {
  readonly label: string;
  readonly value: string;
  readonly onSearch: (q: string | undefined) => void;
}): ReactNode {
  const [text, setText] = useState(value);
  const [seen, setSeen] = useState(value);
  const timer = useRef<number | undefined>(undefined);
  // The address changes by other ways too, such as going back.
  if (seen !== value) {
    setSeen(value);
    if (text.trim() !== value) {
      setText(value);
    }
  }
  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
    },
    [],
  );
  const send = (next: string, delay: number) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      onSearch(next.trim() === '' ? undefined : next.trim());
    }, delay);
  };
  return (
    <form
      role="search"
      className={styles.search}
      onSubmit={(event) => {
        event.preventDefault();
        send(text, 0);
      }}
    >
      <TextField
        type="search"
        label={label}
        hideLabel
        placeholder={`${label} (press /)`}
        value={text}
        onChange={(event) => {
          setText(event.currentTarget.value);
          send(event.currentTarget.value, PAUSE_MS);
        }}
      />
    </form>
  );
}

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
  const change = (patch: Partial<Record<keyof EntrySearch, string | undefined>>): void => {
    const next = Object.entries<string | undefined>({ ...search, ...patch }).filter(
      ([, value]) => value !== undefined,
    );
    onChange(Object.fromEntries(next));
  };
  return (
    <div className={styles.filters}>
      <Search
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
