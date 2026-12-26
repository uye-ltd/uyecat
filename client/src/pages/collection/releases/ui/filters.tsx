import { useState } from 'react';
import type { ReactNode } from 'react';

import type { ReleaseSort, ReleaseType, SourceId } from '@/entities/collection';
import { OwnFilters, parseOwnSearch } from '@/entities/curation';
import { SearchField, Select, sourceName, TextField } from '@/shared/ui';

import type { ReleaseSearch } from '../model/search';

import styles from './releases-page.module.css';

const SOURCES: readonly SourceId[] = ['spotify', 'discogs', 'bandcamp'];

const TYPES: readonly { value: ReleaseType | 'any'; label: string }[] = [
  { value: 'any', label: 'Any type' },
  { value: 'album', label: 'Albums' },
  { value: 'ep', label: 'EPs' },
  { value: 'single', label: 'Singles' },
  { value: 'compilation', label: 'Compilations' },
  { value: 'unknown', label: 'Other' },
];

const SAVED = [
  { value: 'any', label: 'Saved or not' },
  { value: 'saved', label: 'Saved albums' },
  { value: 'unsaved', label: 'Not saved' },
  { value: 'before', label: 'Saved before' },
] as const;

const SORTS: readonly { value: ReleaseSort; label: string }[] = [
  { value: 'name', label: 'By name' },
  { value: 'added', label: 'Recently added' },
  { value: 'year', label: 'Newest year' },
];

const any = <Value extends string>(value: Value | 'any') => (value === 'any' ? undefined : value);

/** A year, reported once it is written out or taken away. */
function YearField({
  label,
  value,
  onChange,
}: {
  readonly label: string;
  readonly value: number | undefined;
  readonly onChange: (year: number | undefined) => void;
}): ReactNode {
  const [text, setText] = useState(String(value ?? ''));
  const [seen, setSeen] = useState(value);
  // The address changes by other ways too, such as going back.
  if (seen !== value) {
    setSeen(value);
    setText(String(value ?? ''));
  }
  return (
    <div className={styles.year}>
      <TextField
        label={label}
        hideLabel
        placeholder={label}
        inputMode="numeric"
        maxLength={4}
        value={text}
        onChange={(event) => {
          const next = event.currentTarget.value;
          setText(next);
          if (next === '' || /^[12]\d{3}$/.test(next)) {
            onChange(next === '' ? undefined : Number(next));
          }
        }}
      />
    </div>
  );
}

/** Search, filters and order of the list of releases. */
export function Filters({
  search,
  onChange,
}: {
  readonly search: ReleaseSearch;
  readonly onChange: (next: ReleaseSearch) => void;
}): ReactNode {
  const change = (patch: { [Key in keyof ReleaseSearch]?: ReleaseSearch[Key] | undefined }) => {
    const next = Object.entries<string | number | true | undefined>({ ...search, ...patch }).filter(
      ([, value]) => value !== undefined,
    );
    onChange(Object.fromEntries(next));
  };
  return (
    <div className={styles.filters}>
      <SearchField
        label="Search releases"
        value={search.q ?? ''}
        onSearch={(q) => {
          change({ q });
        }}
      />
      <Select
        label="Type"
        hideLabel
        value={search.type ?? 'any'}
        options={TYPES}
        onValueChange={(value) => {
          change({ type: any(value) });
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
        label="Saved"
        hideLabel
        value={search.saved ?? 'any'}
        options={SAVED}
        onValueChange={(value) => {
          change({ saved: any(value) });
        }}
      />
      <YearField
        label="From year"
        value={search.from}
        onChange={(from) => {
          change({ from });
        }}
      />
      <YearField
        label="To year"
        value={search.to}
        onChange={(to) => {
          change({ to });
        }}
      />
      <OwnFilters value={parseOwnSearch({ ...search })} onChange={change} />
      <Select
        label="Order"
        hideLabel
        value={search.sort ?? 'name'}
        options={SORTS}
        onValueChange={(value) => {
          change({ sort: value === 'name' ? undefined : value });
        }}
      />
    </div>
  );
}
