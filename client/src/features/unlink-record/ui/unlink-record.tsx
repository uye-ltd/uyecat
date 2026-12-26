import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { decisionOf, matchQueries, useMatchRepository } from '@/entities/match';
import type { Pair, Verdict } from '@/entities/match';
import { getErrorMessage } from '@/shared/api';
import { Button, ConfirmDialog, Status } from '@/shared/ui';

import { buildWords } from '../model/build-words';
import { useUnlink } from '../model/use-unlink';

import styles from './unlink-record.module.css';

/** A pair that has been said to be different, with the way back. */
function Marked({
  applied,
  first,
  pending,
  onUndo,
}: {
  readonly applied: boolean;
  readonly first: string;
  readonly pending: boolean;
  readonly onUndo: () => void;
}): ReactNode {
  return (
    <>
      <Status tone="warning">
        Marked as different.{applied ? '' : ' Takes effect at the next catalog build.'}
      </Status>
      <Button size="sm" disabled={pending} aria-label={`Undo unlinking ${first}`} onClick={onUndo}>
        Undo
      </Button>
    </>
  );
}

/**
 * Takes a record apart from the one it was matched with. The decision waits for the next catalog
 * build and can be taken back.
 */
export function UnlinkRecord({
  pair,
  name,
  linked,
}: {
  readonly pair: Pair;
  /** What the record is called. */
  readonly name: string;
  /** Said already about the pair by the link itself: a confirmed link was confirmed by the user. */
  readonly linked: 'auto' | 'confirmed';
}): ReactNode {
  const decisions = useQuery(matchQueries.latest(useMatchRepository()));
  const decided = decisions.data && decisionOf(decisions.data, pair);
  const before: Verdict | null = linked === 'confirmed' ? 'confirm' : null;
  const change = useUnlink(pair, before);
  const [asking, setAsking] = useState(false);
  return (
    <div className={styles.unlink}>
      {decided?.decision === 'reject' ? (
        <Marked
          applied={decided.applied}
          first={pair.first}
          pending={change.isPending}
          onUndo={() => {
            change.mutate({ undo: true });
          }}
        />
      ) : (
        <Button
          size="sm"
          disabled={change.isPending || decisions.isPending}
          aria-label={`Unlink ${pair.first}`}
          onClick={() => {
            setAsking(true);
          }}
        >
          Unlink
        </Button>
      )}
      <p className={styles.note} aria-live="polite">
        {change.data === undefined ? '' : buildWords(change.data)}
      </p>
      {change.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(change.error)}
        </p>
      )}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title="Unlink this record?"
        description={`“${name}” (${pair.first}) and ${pair.second} will be kept apart. The catalog changes at the next build, and you can undo this.`}
        confirmLabel="Unlink"
        onConfirm={() => {
          setAsking(false);
          change.mutate({ undo: false });
        }}
      />
    </div>
  );
}
