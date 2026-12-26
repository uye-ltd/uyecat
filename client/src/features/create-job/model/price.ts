import type { SourceCost, SourceProblem } from '@/entities/job';
import { formatCount, formatDuration, formatMoment } from '@/shared/lib/time';
import { sourceName } from '@/shared/ui';

/** Why a source could not answer, in words. */
export function problemWords({ kind, message, retry_at }: SourceProblem): string {
  if (kind === 'quota' && retry_at !== null) {
    return `Refuses requests until ${formatMoment(retry_at)}.`;
  }
  if (kind === 'disabled') {
    return `Not available: ${message}.`;
  }
  return kind === 'login' ? `No login or token: ${message}.` : `Could not answer: ${message}.`;
}

/** "about 1,240", "at least 12" or "unknown": never a guess. */
function amount(value: string, atLeast: boolean): string {
  return `${atLeast ? 'at least' : 'about'} ${value}`;
}

export function requestsWords({ requests, at_least }: SourceCost): string {
  return requests === null ? 'unknown' : amount(formatCount(requests), at_least);
}

export function timeWords({ seconds, at_least }: SourceCost): string {
  return seconds === null ? 'unknown' : amount(formatDuration(seconds), at_least);
}

/** The price of the whole job. Sources run side by side, so the slowest sets the time. */
export function totalWords(costs: readonly SourceCost[]): string {
  const known = costs.filter((cost) => cost.requests !== null);
  const unknown = costs.filter((cost) => cost.requests === null);
  const rest = unknown.map(({ source }) => sourceName(source)).join(' and ');
  if (known.length === 0) {
    return `The cost on ${rest} is not known before the job runs.`;
  }
  const atLeast = known.some((cost) => cost.at_least) || unknown.length > 0;
  const requests = known.reduce((sum, cost) => sum + (cost.requests ?? 0), 0);
  const seconds = Math.max(...known.map((cost) => cost.seconds ?? 0));
  const total = amount(`${formatCount(requests)} requests, ${formatDuration(seconds)}`, atLeast);
  const more = unknown.length === 0 ? '' : ` The cost on ${rest} is not known.`;
  return `${total.charAt(0).toUpperCase()}${total.slice(1)}.${more}`;
}
