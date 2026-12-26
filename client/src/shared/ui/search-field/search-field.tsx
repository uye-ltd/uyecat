import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { TextField } from '../text-field';

import styles from './search-field.module.css';

// Long enough that a typed name is asked for once.
const PAUSE_MS = 300;

/** The search box of a list: what is typed is reported a moment after the typing stops. */
export function SearchField({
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
        maxLength={200}
        value={text}
        onChange={(event) => {
          setText(event.currentTarget.value);
          send(event.currentTarget.value, PAUSE_MS);
        }}
      />
    </form>
  );
}
