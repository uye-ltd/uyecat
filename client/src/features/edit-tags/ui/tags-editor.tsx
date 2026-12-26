import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import type { ReactNode } from 'react';

import { MAX_TAG_LENGTH, ownChanged, ownQueries, useCurationRepository } from '@/entities/curation';
import type { Own, Subject } from '@/entities/curation';
import { getErrorMessage } from '@/shared/api';
import { Button, Icon, TextField } from '@/shared/ui';

import styles from './tags-editor.module.css';

/** The tags of an entry, with the ones already in use suggested. */
export function TagsEditor({
  subject,
  own,
}: {
  readonly subject: Subject;
  readonly own: Own;
}): ReactNode {
  const repository = useCurationRepository();
  const client = useQueryClient();
  const listId = useId();
  const [draft, setDraft] = useState('');
  const summary = useQuery(ownQueries.summary(repository));
  const change = useMutation({
    mutationFn: ({ tag, remove }: { tag: string; remove: boolean }) =>
      remove ? repository.removeTag(subject, tag) : repository.addTag(subject, tag),
    onSuccess: async (next, { remove }) => {
      if (!remove) {
        setDraft('');
      }
      await ownChanged(client, repository, subject, next);
    },
  });
  const has = new Set(own.tags.map((tag) => tag.toLowerCase()));
  const suggested = summary.data?.tags.filter(({ tag }) => !has.has(tag.toLowerCase())) ?? [];
  return (
    <div className={styles.editor}>
      {own.tags.length > 0 && (
        <ul className={styles.tags} aria-label="Tags">
          {own.tags.map((tag) => (
            <li key={tag} className={styles.tag}>
              <span className={styles.name}>{tag}</span>
              <Button
                variant="quiet"
                size="sm"
                square
                aria-label={`Remove tag ${tag}`}
                disabled={change.isPending}
                onClick={() => {
                  change.mutate({ tag, remove: true });
                }}
              >
                <Icon name="close" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault();
          const tag = draft.trim();
          if (tag !== '' && !change.isPending) {
            change.mutate({ tag, remove: false });
          }
        }}
      >
        <TextField
          label="Add a tag"
          list={listId}
          autoComplete="off"
          maxLength={MAX_TAG_LENGTH}
          value={draft}
          onValueChange={setDraft}
        />
        <datalist id={listId}>
          {suggested.map(({ tag }) => (
            <option key={tag} value={tag} />
          ))}
        </datalist>
        <Button type="submit" disabled={change.isPending || draft.trim() === ''}>
          Add
        </Button>
      </form>
      {change.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(change.error)}
        </p>
      )}
    </div>
  );
}
