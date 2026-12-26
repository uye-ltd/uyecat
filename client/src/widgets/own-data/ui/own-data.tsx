import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { ownQueries, useCurationRepository } from '@/entities/curation';
import type { Subject } from '@/entities/curation';
import { NoteEditor } from '@/features/edit-note';
import { TagsEditor } from '@/features/edit-tags';
import { HideEntry } from '@/features/hide-entry';
import { FavouriteToggle } from '@/features/toggle-favourite';
import { Panel, QueryView } from '@/shared/ui';

import styles from './own-data.module.css';

/** What the user says of an entry: favourite, hidden, tags and a note. */
export function OwnData({ kind, id }: Subject): ReactNode {
  const query = useQuery(ownQueries.show(useCurationRepository(), { kind, id }));
  return (
    <div className={styles.block}>
      <Panel title="Your marks">
        <QueryView query={query} loading="Loading your marks" failure="Could not load your marks">
          {(own) => (
            // Keyed by the entry, so what was typed for one never shows on another.
            <div key={`${kind} ${String(id)}`} className={styles.data}>
              <div className={styles.keys}>
                <FavouriteToggle subject={{ kind, id }} own={own} />
                <HideEntry subject={{ kind, id }} own={own} />
              </div>
              <TagsEditor subject={{ kind, id }} own={own} />
              <NoteEditor subject={{ kind, id }} own={own} />
            </div>
          )}
        </QueryView>
      </Panel>
    </div>
  );
}
