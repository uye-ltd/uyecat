import type { ReactNode } from 'react';

import type { Marks } from '../model/curation';

import styles from './own-marks.module.css';

/** What the user has said of an entry, beside its name in a list. */
export function OwnMarks({ marks }: { readonly marks: Marks }): ReactNode {
  const { favourite, hidden, noted, tags } = marks;
  if (!favourite && !hidden && !noted && tags.length === 0) {
    return null;
  }
  return (
    <span className={styles.marks}>
      {favourite && <span className={styles.favourite}>Favourite</span>}
      {hidden && <span className={styles.mark}>Hidden</span>}
      {noted && <span className={styles.mark}>Note</span>}
      {tags.map((tag) => (
        <span key={tag} className={styles.tag}>
          {tag}
        </span>
      ))}
    </span>
  );
}
