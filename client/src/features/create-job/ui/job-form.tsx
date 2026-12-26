import { useQuery } from '@tanstack/react-query';
import { useEffect, useEffectEvent, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { jobQueries, useJobRepository } from '@/entities/job';
import type { GoalSpec, Job } from '@/entities/job';
import { getErrorMessage } from '@/shared/api';
import {
  Button,
  ConfirmDialog,
  ErrorState,
  Panel,
  sourceName,
  Spinner,
  Status,
  VisuallyHidden,
} from '@/shared/ui';

import { totalWords } from '../model/price';
import {
  draftOf,
  EMPTY_DRAFT,
  includedSources,
  knownOf,
  needsName,
  searchKey,
  specOf,
  toRequest,
} from '../model/sentence';
import type { Draft, Prefill } from '../model/sentence';
import { useCreateJob } from '../model/use-create-job';
import { usePreview } from '../model/use-preview';
import type { Preview } from '../model/use-preview';

import { Options } from './options';
import { PreviewTable } from './preview-table';
import { Sentence } from './sentence';

import styles from './job-form.module.css';

function canPreview(draft: Draft, spec: GoalSpec): boolean {
  return draft.sources.length > 0 && (!needsName(spec) || draft.query.trim() !== '');
}

function Start({
  draft,
  spec,
  preview,
  onCreated,
}: {
  readonly draft: Draft;
  readonly spec: GoalSpec;
  readonly preview: Preview;
  readonly onCreated: (job: Job) => void;
}): ReactNode {
  const create = useCreateJob(onCreated);
  const [asking, setAsking] = useState(false);
  const { costs } = preview;
  if (costs === null) {
    return null;
  }
  const estimates = Object.fromEntries(
    costs.flatMap(({ source, requests }) => (requests === null ? [] : [[source, requests]])),
  );
  const hidden = costs.filter((cost) => cost.hidden).map(({ source }) => sourceName(source));
  const start = (): void => {
    create.mutate({
      ...toRequest(draft, spec, preview.chosen),
      repeat: draft.repeat,
      estimated_requests: estimates,
    });
  };
  return (
    <div className={styles.start}>
      <p>
        <b>{totalWords(costs)}</b> Priced as if nothing of it were stored yet.
      </p>
      {hidden.length > 0 && (
        <Status tone="warning">
          You have hidden this on {hidden.join(', ')}: repeats will pass over it.
        </Status>
      )}
      <Button
        variant="primary"
        disabled={create.isPending || preview.busy}
        onClick={() => {
          if (hidden.length > 0) {
            setAsking(true);
          } else {
            start();
          }
        }}
      >
        Start job
      </Button>
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title="Collect something you have hidden?"
        description="You chose not to scan it. This job runs once anyway; it stays hidden."
        confirmLabel="Start anyway"
        onConfirm={() => {
          setAsking(false);
          start();
        }}
      />
      {create.isError && (
        <p role="alert" className={styles.error}>
          {getErrorMessage(create.error)}
        </p>
      )}
    </div>
  );
}

/** What the sources said, and that it is ready, for those who cannot see it appear. */
function Answers({
  draft,
  spec,
  preview,
}: {
  readonly draft: Draft;
  readonly spec: GoalSpec;
  readonly preview: Preview;
}): ReactNode {
  const { candidates, costs } = preview;
  const none = candidates !== null && includedSources(draft, spec, preview.chosen).length === 0;
  return (
    <>
      {(candidates !== null || costs !== null) && (
        <PreviewTable sources={draft.sources} preview={preview} />
      )}
      {none && (
        <p role="alert" className={styles.empty}>
          No source found it, so there is nothing to start.
        </p>
      )}
      <VisuallyHidden>
        <span aria-live="polite">
          {costs === null ? '' : `Preview ready. ${totalWords(costs)}`}
        </span>
      </VisuallyHidden>
    </>
  );
}

/** Asks for the preview of a prefilled job, once. */
function usePreviewAtOnce(wanted: boolean, run: () => void): void {
  const asked = useRef(false);
  const ask = useEffectEvent(run);
  useEffect(() => {
    if (wanted && !asked.current) {
      asked.current = true;
      ask();
    }
  }, [wanted]);
}

/** The subjects of a prefill hold while the sentence still asks for what it was filled with. */
function stillKnown(draft: Draft, prefill: Prefill | undefined) {
  return prefill !== undefined && searchKey(draft) === searchKey(draftOf(prefill))
    ? knownOf(prefill)
    : {};
}

function Form({
  goals,
  prefill,
  onCreated,
}: {
  readonly goals: readonly GoalSpec[];
  readonly prefill: Prefill | undefined;
  readonly onCreated: (job: Job) => void;
}): ReactNode {
  const [draft, setDraft] = useState(() =>
    prefill ? draftOf(prefill, specOf(goals, prefill.goal)) : EMPTY_DRAFT,
  );
  const spec = specOf(goals, draft.goal);
  const preview = usePreview(draft, spec, stillKnown(draft, prefill));
  usePreviewAtOnce(prefill !== undefined && spec !== undefined, preview.run);
  if (spec === undefined) {
    return <p className={styles.empty}>The server offers no jobs.</p>;
  }
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (canPreview(draft, spec)) {
          preview.run();
        }
      }}
    >
      <Sentence draft={draft} goals={goals} spec={spec} onChange={setDraft} />
      <Options draft={draft} spec={spec} onChange={setDraft} />
      <div className={styles.actions}>
        <Button type="submit" disabled={preview.busy || !canPreview(draft, spec)}>
          {preview.outdated ? 'Update the price' : 'Preview'}
        </Button>
        {preview.busy && <Spinner label="Asking the sources" />}
        {preview.error !== null && (
          <p role="alert" className={styles.error}>
            {getErrorMessage(preview.error)}
          </p>
        )}
      </div>
      <Answers draft={draft} spec={spec} preview={preview} />
      <Start
        draft={draft}
        spec={spec}
        preview={preview}
        onCreated={(job) => {
          setDraft({
            ...EMPTY_DRAFT,
            goal: draft.goal,
            depth: draft.depth,
            sources: draft.sources,
          });
          preview.clear();
          onCreated(job);
        }}
      />
    </form>
  );
}

/** A new job written as a sentence, previewed, and started. A `prefill` is previewed at once. */
export function JobForm({
  prefill,
  onCreated,
}: {
  readonly prefill?: Prefill | undefined;
  readonly onCreated: (job: Job) => void;
}): ReactNode {
  const goals = useQuery(jobQueries.goals(useJobRepository()));
  return (
    <Panel title="New job" aside="Nothing runs until you press Start">
      {goals.data === undefined && !goals.isError && <Spinner label="Loading the form" />}
      {goals.isError && (
        <ErrorState
          title="Could not load the form"
          message={getErrorMessage(goals.error)}
          onRetry={() => {
            void goals.refetch();
          }}
        />
      )}
      {goals.data !== undefined && (
        <Form goals={goals.data} prefill={prefill} onCreated={onCreated} />
      )}
    </Panel>
  );
}
