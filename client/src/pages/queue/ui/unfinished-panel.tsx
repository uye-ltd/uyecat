import { useQuery } from '@tanstack/react-query';
import { useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import {
  currentSteps,
  JobAnnouncer,
  jobQueries,
  jobState,
  SourceProgress,
  titleOf,
  useJobRepository,
} from '@/entities/job';
import type { Job, JobPage } from '@/entities/job';
import { JobActions, useMoveJob } from '@/features/control-job';
import { formatCount } from '@/shared/lib/time';
import { Button, Panel, QueryView, Status, VisuallyHidden } from '@/shared/ui';

import { JobLink } from './job-link';

import styles from './queue-page.module.css';

interface Move {
  /** The job before which to go; null is the end. */
  readonly before: string | null;
}

/** Where the keys "up" and "down" take a job; null at the ends of the queue. */
function steps(jobs: readonly Job[], index: number): { up: Move | null; down: Move | null } {
  return {
    up: index === 0 ? null : { before: jobs[index - 1]?.id ?? null },
    down: index === jobs.length - 1 ? null : { before: jobs[index + 2]?.id ?? null },
  };
}

/** Where a job dragged onto another goes: before it going up, after it going down. */
function dropped(jobs: readonly Job[], from: string, onto: string): Move | null {
  const source = jobs.findIndex((job) => job.id === from);
  const target = jobs.findIndex((job) => job.id === onto);
  if (source === -1 || target === -1 || source === target) {
    return null;
  }
  return { before: source > target ? onto : (jobs[target + 1]?.id ?? null) };
}

function MoveKey({
  label,
  title,
  move,
  onMove,
  children,
}: {
  readonly label: string;
  readonly title: string;
  readonly move: Move | null;
  readonly onMove: (move: Move, key: HTMLElement) => void;
  readonly children: string;
}): ReactNode {
  return (
    <Button
      square
      aria-label={`${label}: ${title}`}
      // Stays focusable at the end of the queue, where the focus would be lost.
      aria-disabled={move === null}
      onClick={(event) => {
        if (move !== null) {
          onMove(move, event.currentTarget);
        }
      }}
    >
      {children}
    </Button>
  );
}

function Queue({ page }: { readonly page: JobPage }): ReactNode {
  const { items } = page;
  const move = useMoveJob();
  const [dragged, setDragged] = useState<string | null>(null);
  const [moved, setMoved] = useState('');
  const focused = useRef<HTMLElement | null>(null);
  // A row that changes its place may lose the focus on the way.
  useLayoutEffect(() => {
    focused.current?.focus();
  }, [items]);

  const moveTo = (job: Job, { before }: Move): void => {
    move.mutate(
      { id: job.id, before },
      {
        onSuccess: (queue) => {
          const place = queue.items.findIndex(({ id }) => id === job.id) + 1;
          setMoved(`${titleOf(job)} is now number ${formatCount(place)} in the queue.`);
        },
      },
    );
  };

  if (items.length === 0) {
    return <p className={styles.empty}>Nothing is queued. A new job is made on the dashboard.</p>;
  }
  return (
    <>
      <ol className={styles.list}>
        {items.map((job, index) => {
          const title = titleOf(job);
          const { up, down } = steps(items, index);
          const onMove = (to: Move, key: HTMLElement) => {
            focused.current = key;
            moveTo(job, to);
          };
          return (
            // Dragging is a shortcut of the pointer; the keys of the row move the job too.
            // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- see above
            <li
              key={job.id}
              aria-label={title}
              className={styles.job}
              draggable
              onDragStart={(event) => {
                event.dataTransfer.setData('text/plain', job.id);
                setDragged(job.id);
              }}
              onDragEnd={() => {
                setDragged(null);
              }}
              onDragOver={(event) => {
                if (dragged !== null) {
                  event.preventDefault();
                }
              }}
              onDrop={(event) => {
                event.preventDefault();
                const to = dragged === null ? null : dropped(items, dragged, job.id);
                const from = items.find(({ id }) => id === dragged);
                if (to !== null && from !== undefined) {
                  focused.current = null;
                  moveTo(from, to);
                }
              }}
            >
              <div className={styles.head}>
                <span className={styles.handle} aria-hidden="true">
                  ⠿
                </span>
                <b className={styles.title}>
                  <JobLink id={job.id}>{title}</JobLink>
                </b>
                <Status tone={jobState(job.state).tone}>{jobState(job.state).text}</Status>
                <span className={styles.keys}>
                  <MoveKey label="Move up" title={title} move={up} onMove={onMove}>
                    ↑
                  </MoveKey>
                  <MoveKey label="Move down" title={title} move={down} onMove={onMove}>
                    ↓
                  </MoveKey>
                  <JobActions job={job} title={title} />
                </span>
              </div>
              <SourceProgress steps={currentSteps(job.steps)} />
            </li>
          );
        })}
      </ol>
      <VisuallyHidden>
        <span aria-live="polite">{moved}</span>
      </VisuallyHidden>
      <JobAnnouncer
        jobs={items.map((job) => ({
          id: job.id,
          title: titleOf(job),
          state: jobState(job.state).text,
        }))}
      />
    </>
  );
}

/** The jobs that are not over, in the order they are taken. */
export function UnfinishedPanel(): ReactNode {
  const queue = useQuery(jobQueries.queue(useJobRepository()));
  return (
    <Panel
      title="Unfinished"
      aside={
        queue.data === undefined
          ? undefined
          : `${formatCount(queue.data.total)} in order. Drag, or use the arrows.`
      }
    >
      <QueryView query={queue} loading="Loading the queue" failure="Could not load the queue">
        {(page) => <Queue page={page} />}
      </QueryView>
    </Panel>
  );
}
