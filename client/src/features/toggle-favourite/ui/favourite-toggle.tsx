import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { ownChanged, useCurationRepository } from '@/entities/curation';
import type { Own, Subject } from '@/entities/curation';
import { getErrorMessage } from '@/shared/api';
import { Button, useToast } from '@/shared/ui';

/** Marks an entry as a favourite, or takes the mark away. */
export function FavouriteToggle({
  subject,
  own,
}: {
  readonly subject: Subject;
  readonly own: Own;
}): ReactNode {
  const repository = useCurationRepository();
  const client = useQueryClient();
  const toast = useToast();
  const change = useMutation({
    mutationFn: (favourite: boolean) => repository.change(subject, { favourite }),
    onSuccess: (next) => ownChanged(client, repository, subject, next),
    onError: (error) => {
      toast({ title: 'Not saved', description: getErrorMessage(error), danger: true });
    },
  });
  return (
    <Button
      aria-pressed={own.favourite}
      disabled={change.isPending}
      onClick={() => {
        change.mutate(!own.favourite);
      }}
    >
      Favourite
    </Button>
  );
}
