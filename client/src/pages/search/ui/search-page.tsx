import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { collectionQueries, useCollectionRepository } from '@/entities/collection';
import { QueryView, TextField, VisuallyHidden } from '@/shared/ui';

import { Results } from './results';

import styles from './search-page.module.css';

const PAUSE_MS = 250;
const SHOWN = 8;

function Found({ q }: { readonly q: string }): ReactNode {
  const results = useQuery({
    ...collectionQueries.search(useCollectionRepository(), q, SHOWN),
    placeholderData: keepPreviousData,
  });
  return (
    <QueryView query={results} loading="Searching" failure="Could not search">
      {(found) => <Results results={found} q={q} />}
    </QueryView>
  );
}

/** One field over everything in the catalog. */
export function SearchPage({
  q,
  onSearch,
}: {
  readonly q: string;
  readonly onSearch: (q: string) => void;
}): ReactNode {
  const [text, setText] = useState(q);
  const [seen, setSeen] = useState(q);
  const timer = useRef<number | undefined>(undefined);
  if (seen !== q) {
    setSeen(q);
    if (text.trim() !== q) {
      setText(q);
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
      onSearch(next.trim());
    }, delay);
  };
  return (
    <>
      <h1>
        <VisuallyHidden>Search</VisuallyHidden>
      </h1>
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
          label="Search the catalog"
          hideLabel
          placeholder="Search artists, labels, releases, tracks"
          // The page is for typing; opening it is asking to search.
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the search key leads here to type
          autoFocus
          value={text}
          maxLength={200}
          onChange={(event) => {
            setText(event.currentTarget.value);
            send(event.currentTarget.value, PAUSE_MS);
          }}
        />
      </form>
      {q === '' ? <p className={styles.note}>Type a name or a title.</p> : <Found q={q} />}
    </>
  );
}
