import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { MAX_NOTE_LENGTH, ownChanged, useCurationRepository } from '@/entities/curation';
import type { Own, Subject } from '@/entities/curation';
import { getErrorMessage } from '@/shared/api';
import { formatMoment } from '@/shared/lib/time';
import { Button, TextArea } from '@/shared/ui';

import { useDraft } from '../model/draft';

import styles from './note-editor.module.css';

/** Where the text stands against what is stored. */
function stateWords(changed: boolean, savedAt: string | null): string {
  if (changed) {
    return 'Not saved yet';
  }
  return savedAt === null ? '' : `Saved ${formatMoment(savedAt)}`;
}

/** The note on an entry, saved when asked. */
export function NoteEditor({
  subject,
  own,
}: {
  readonly subject: Subject;
  readonly own: Own;
}): ReactNode {
  const repository = useCurationRepository();
  const client = useQueryClient();
  const [draft, setDraft] = useDraft(subject);
  const save = useMutation({
    mutationFn: (note: string) => repository.change(subject, { note }),
    onSuccess: async (next) => {
      setDraft(null);
      await ownChanged(client, repository, subject, next);
    },
  });
  const changed = draft !== null && draft.trim() !== own.note;
  return (
    <form
      className={styles.editor}
      onSubmit={(event) => {
        event.preventDefault();
        if (changed && !save.isPending) {
          save.mutate(draft.trim());
        }
      }}
    >
      <TextArea
        label="Note"
        rows={3}
        maxLength={MAX_NOTE_LENGTH}
        readOnly={save.isPending}
        value={draft ?? own.note}
        onChange={(event) => {
          setDraft(event.target.value);
        }}
      />
      <div className={styles.actions}>
        <Button type="submit" disabled={!changed || save.isPending}>
          Save note
        </Button>
        {changed && (
          <Button
            variant="quiet"
            disabled={save.isPending}
            onClick={() => {
              setDraft(null);
            }}
          >
            Discard changes
          </Button>
        )}
        <span className={styles.state} aria-live="polite">
          {stateWords(changed, own.noted_at)}
        </span>
      </div>
      {save.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(save.error)}
        </p>
      )}
    </form>
  );
}
