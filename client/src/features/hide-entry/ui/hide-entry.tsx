import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { ownChanged, useCurationRepository } from '@/entities/curation';
import type { Own, OwnKind, Subject } from '@/entities/curation';
import { getErrorMessage } from '@/shared/api';
import { Button, ConfirmDialog, Status, useToast } from '@/shared/ui';

import styles from './hide-entry.module.css';

const SCANS =
  'It is left out of lists and search, and scans stop collecting it. What is already stored stays, and its releases and tracks stay in their lists. You can undo this.';
const LISTS = 'It is left out of lists and search. Nothing stored is deleted. You can undo this.';

const WORDS: Readonly<Record<OwnKind, { title: string; button: string; what: string }>> = {
  artist: { title: 'Hide this artist?', button: 'Hide and don’t scan', what: SCANS },
  label: { title: 'Hide this label?', button: 'Hide and don’t scan', what: SCANS },
  group: { title: 'Hide this release?', button: 'Hide', what: LISTS },
  track: { title: 'Hide this track?', button: 'Hide', what: LISTS },
};

/** Takes an entry out of the lists, and an artist or a label out of the scans, or puts it back. */
export function HideEntry({
  subject,
  own,
}: {
  readonly subject: Subject;
  readonly own: Own;
}): ReactNode {
  const repository = useCurationRepository();
  const client = useQueryClient();
  const toast = useToast();
  const [asking, setAsking] = useState(false);
  const change = useMutation({
    mutationFn: (hidden: boolean) => repository.change(subject, { hidden }),
    onSuccess: async (next, hidden) => {
      if (hidden) {
        toast({
          title: 'Hidden',
          action: {
            label: 'Undo',
            onSelect: () => {
              change.mutate(false);
            },
          },
        });
      }
      await ownChanged(client, repository, subject, next);
    },
    onError: (error) => {
      toast({ title: 'Not saved', description: getErrorMessage(error), danger: true });
    },
  });
  const { title, button, what } = WORDS[subject.kind];
  if (own.hidden) {
    const scans = subject.kind === 'artist' || subject.kind === 'label';
    return (
      <div className={styles.hidden}>
        <Status tone="warning">
          Hidden from lists and search{scans ? '; scans pass over it' : ''}.
        </Status>
        <Button
          disabled={change.isPending}
          onClick={() => {
            change.mutate(false);
          }}
        >
          Show again
        </Button>
      </div>
    );
  }
  return (
    <>
      <Button
        disabled={change.isPending}
        onClick={() => {
          setAsking(true);
        }}
      >
        {button}
      </Button>
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={title}
        description={what}
        confirmLabel="Hide"
        onConfirm={() => {
          setAsking(false);
          change.mutate(true);
        }}
      />
    </>
  );
}
