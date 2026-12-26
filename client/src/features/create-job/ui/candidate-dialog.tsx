import { useState } from 'react';
import type { ReactNode } from 'react';

import type { Candidate, Candidates } from '@/entities/job';
import { Button, Dialog, sourceName, Spinner, TextField } from '@/shared/ui';

import { CandidateInfo } from './candidate';

import styles from './candidate-dialog.module.css';

/** The candidates of one source to choose from, with a search for when none is the right one. */
export function CandidateDialog({
  candidates,
  chosen,
  searching,
  onSearch,
  onChoose,
  onClose,
}: {
  readonly candidates: Candidates;
  readonly chosen: Candidate | undefined;
  readonly searching: boolean;
  readonly onSearch: (query: string) => void;
  readonly onChoose: (candidate: Candidate) => void;
  readonly onClose: () => void;
}): ReactNode {
  const [query, setQuery] = useState('');
  const source = sourceName(candidates.source);
  const chosenWord = ({ key }: Candidate) => (key === chosen?.key ? 'Chosen' : 'Choose');
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) {
          onClose();
        }
      }}
      title={`Choose on ${source}`}
      description="Namesakes are common: check the followers, the genres and the page."
    >
      <form
        className={styles.search}
        onSubmit={(event) => {
          event.preventDefault();
          // The dialog is inside the form of the job.
          event.stopPropagation();
          if (query.trim() !== '') {
            onSearch(query.trim());
          }
        }}
      >
        <TextField
          label={`Another name or link for ${source}`}
          value={query}
          onChange={(event) => {
            setQuery(event.currentTarget.value);
          }}
        />
        <Button type="submit" disabled={searching}>
          Search
        </Button>
      </form>
      {searching && <Spinner label={`Searching ${source}`} />}
      {candidates.problem !== null && <p role="alert">{candidates.problem.message}</p>}
      {candidates.found.length === 0 && candidates.problem === null && <p>Nothing found.</p>}
      <ul className={styles.list} aria-label={`Found on ${source}`}>
        {candidates.found.map((candidate) => (
          <li key={candidate.key} className={styles.item}>
            <CandidateInfo candidate={candidate} source={source} />
            <Button
              // The name says which one; the word says whether it is the one chosen.
              aria-label={`${chosenWord(candidate)} ${candidate.detail || candidate.name}`}
              onClick={() => {
                onChoose(candidate);
                onClose();
              }}
            >
              {chosenWord(candidate)}
            </Button>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
