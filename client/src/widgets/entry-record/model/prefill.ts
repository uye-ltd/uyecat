import type { Completeness, Prefill } from '@/entities/collection';

/** One job that loads everything there is to load: the prefills of the sources put together. */
export function prefillOfAll(completeness: readonly Completeness[]): Prefill | null {
  const jobs = completeness.flatMap(({ job }) => (job === null ? [] : [job]));
  const [first] = jobs;
  if (first === undefined) {
    return null;
  }
  return {
    goal: first.goal,
    query: first.query,
    sources: [...new Set(jobs.flatMap(({ sources }) => sources))],
    // Of two records of one source a job takes one; the other keeps its own key below.
    subjects: Object.fromEntries(
      [...jobs].reverse().flatMap(({ subjects }) => Object.entries(subjects)),
    ),
  };
}
