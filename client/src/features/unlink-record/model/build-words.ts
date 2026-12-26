import type { DecisionOutcome } from '@/entities/match';
import { formatMoment } from '@/shared/lib/time';

/** When the catalog will show what was decided. */
export function buildWords({ build }: DecisionOutcome): string {
  if (build.running_since !== null) {
    return 'A build is running now; this takes effect with it or the next one.';
  }
  if (!build.due) {
    return 'The catalog is up to date with your decisions.';
  }
  return build.next_at === null
    ? 'A catalog build is due.'
    : `A catalog build is due, not before ${formatMoment(build.next_at)}.`;
}
