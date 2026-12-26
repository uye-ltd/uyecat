import type { ReactNode } from 'react';

import type { Candidate } from '@/entities/job';
import { formatCount } from '@/shared/lib/time';

import styles from './candidate.module.css';

/** What tells a candidate from its namesakes. */
function facts({ followers, genres, detail }: Candidate): string {
  return [
    detail,
    followers === null ? '' : `${formatCount(followers)} followers`,
    genres.slice(0, 3).join(', '),
  ]
    .filter(Boolean)
    .join(' · ');
}

/** One artist, label or page as a source knows it. */
export function CandidateInfo({
  candidate,
  source,
}: {
  readonly candidate: Candidate;
  readonly source: string;
}): ReactNode {
  return (
    <span className={styles.candidate}>
      {candidate.image_url !== '' && (
        <img className={styles.image} src={candidate.image_url} alt="" width="40" height="40" />
      )}
      <span className={styles.text}>
        <b>{candidate.name}</b>
        <span className={styles.facts}>{facts(candidate)}</span>
        {candidate.url !== '' && (
          <a href={candidate.url} target="_blank" rel="noreferrer">
            {`Open on ${source}`}
          </a>
        )}
      </span>
    </span>
  );
}
