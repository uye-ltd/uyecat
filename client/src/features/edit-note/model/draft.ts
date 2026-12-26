import { useState } from 'react';

import type { Subject } from '@/entities/curation';

const keyOf = ({ kind, id }: Subject) => `note-draft:${kind}:${String(id)}`;

// Storage can be refused by the browser; the draft then lives as long as the page is open.
function stored(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function keep(key: string, text: string | null): void {
  try {
    if (text === null) {
      sessionStorage.removeItem(key);
    } else {
      sessionStorage.setItem(key, text);
    }
  } catch {
    // As above.
  }
}

/**
 * Text of a note that is not saved yet. It outlives the page it was typed on, so leaving by a
 * link or a reload loses nothing.
 */
export function useDraft(subject: Subject): [string | null, (next: string | null) => void] {
  const key = keyOf(subject);
  const [draft, setDraft] = useState(() => stored(key));
  return [
    draft,
    (next) => {
      keep(key, next);
      setDraft(next);
    },
  ];
}
