import { useState } from 'react';
import type { ReactNode } from 'react';

import type { Candidates, SourceCost, SourceId } from '@/entities/job';
import { Button, sourceName, Status } from '@/shared/ui';

import { problemWords, requestsWords, timeWords } from '../model/price';
import type { Preview } from '../model/use-preview';

import { CandidateInfo } from './candidate';
import { CandidateDialog } from './candidate-dialog';

import styles from './preview-table.module.css';

function Found({
  source,
  preview,
  asked,
}: {
  readonly source: SourceId;
  readonly preview: Preview;
  readonly asked: Candidates | undefined;
}): ReactNode {
  const chosen = preview.chosen[source];
  if (asked === undefined) {
    return <span>Your library</span>;
  }
  if (chosen !== undefined) {
    return <CandidateInfo candidate={chosen} source={sourceName(source)} />;
  }
  const why = asked.problem === null ? 'Nothing found.' : problemWords(asked.problem);
  return <Status tone="warning">{why} Left out of the job.</Status>;
}

function Price({ cost }: { readonly cost: SourceCost | undefined }): ReactNode {
  if (cost === undefined) {
    return null;
  }
  if (cost.problem !== null) {
    return (
      <span className={styles.problem}>
        <Status tone="warning">{problemWords(cost.problem)}</Status>
      </span>
    );
  }
  return (
    <>
      <span className={styles.number}>Requests: {requestsWords(cost)}</span>
      <span className={styles.number}>Time: {timeWords(cost)}</span>
    </>
  );
}

/** What each source found and what it would cost, to be confirmed or corrected per source. */
export function PreviewTable({
  sources,
  preview,
}: {
  readonly sources: readonly SourceId[];
  readonly preview: Preview;
}): ReactNode {
  const [changing, setChanging] = useState<SourceId | null>(null);
  const asked = (source: SourceId) =>
    preview.candidates?.find((candidates) => candidates.source === source);
  const open = changing === null ? undefined : asked(changing);
  return (
    <>
      <ul className={styles.list} aria-label="Preview by source">
        {sources.map((source) => (
          <li key={source} className={styles.row} aria-label={sourceName(source)}>
            <b>{sourceName(source)}</b>
            <Found source={source} preview={preview} asked={asked(source)} />
            <span className={styles.price}>
              <Price cost={preview.costs?.find((cost) => cost.source === source)} />
            </span>
            {asked(source) !== undefined && (
              <span className={styles.change}>
                <Button
                  aria-label={`Change the match on ${sourceName(source)}`}
                  onClick={() => {
                    setChanging(source);
                  }}
                >
                  Change
                </Button>
              </span>
            )}
          </li>
        ))}
      </ul>
      {open !== undefined && (
        <CandidateDialog
          candidates={open}
          chosen={preview.chosen[open.source]}
          searching={preview.searching}
          onSearch={(query) => {
            preview.search(open.source, query);
          }}
          onChoose={(candidate) => {
            preview.choose(open.source, candidate);
          }}
          onClose={() => {
            setChanging(null);
          }}
        />
      )}
    </>
  );
}
