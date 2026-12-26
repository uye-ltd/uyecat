import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';

import { useJobRepository } from '@/entities/job';
import type {
  Candidate,
  Candidates,
  GoalSpec,
  JobRequest,
  SourceCost,
  SourceId,
} from '@/entities/job';

import { includedSources, searchKey, toRequest } from './sentence';
import type { Draft } from './sentence';

type Chosen = Partial<Record<SourceId, Candidate>>;

interface Found {
  /** The draft the candidates were looked for. */
  readonly key: string;
  readonly candidates: readonly Candidates[];
  readonly chosen: Chosen;
}

interface Priced {
  /** The sentence the price was asked for, and the request that was priced. */
  readonly key: string;
  readonly request: string;
  readonly costs: readonly SourceCost[];
}

/** Before the sources have been asked. */
const NOTHING: { readonly candidates: null; readonly chosen: Chosen } = {
  candidates: null,
  chosen: {},
};

const firstOfEach = (candidates: readonly Candidates[]): Chosen =>
  Object.fromEntries(
    candidates.flatMap(({ source, found }) => (found[0] ? [[source, found[0]]] : [])),
  );

/** The price of the request that was last asked about. */
function usePrice(draft: Draft, spec: GoalSpec | undefined) {
  const repository = useJobRepository();
  const [priced, setPriced] = useState<Priced | null>(null);
  const price = useMutation({
    mutationFn: async ({ key, request }: { key: string; request: JobRequest }) => ({
      key,
      request: JSON.stringify(request),
      costs: await repository.price(request),
    }),
    onSuccess: setPriced,
  });
  return {
    price,
    priced: priced?.key === searchKey(draft) ? priced : null,
    priceFor: (chosen: Chosen): void => {
      if (spec !== undefined && includedSources(draft, spec, chosen).length > 0) {
        price.mutate({ key: searchKey(draft), request: toRequest(draft, spec, chosen) });
      }
    },
    forget: (): void => {
      price.reset();
      setPriced(null);
    },
  };
}

/**
 * Whom each source knows by the name, and which of them the user means. A source in `known` is not
 * asked: it has been found already, and a search by name could offer a namesake.
 */
function useCandidates(draft: Draft, known: Chosen, onFound: (chosen: Chosen) => void) {
  const repository = useJobRepository();
  const [found, setFound] = useState<Found | null>(null);
  const find = useMutation({
    mutationFn: async (asked: Draft) => {
      const unknown = asked.sources.filter((source) => known[source] === undefined);
      const found =
        unknown.length === 0
          ? []
          : await repository.findCandidates(asked.goal, unknown, asked.query.trim());
      return {
        key: searchKey(asked),
        candidates: asked.sources.flatMap((source): Candidates[] => {
          const subject = known[source];
          return subject === undefined
            ? found.filter((answer) => answer.source === source)
            : [{ source, found: [subject], problem: null }];
        }),
      };
    },
    onSuccess: ({ key, candidates }) => {
      const chosen = firstOfEach(candidates);
      setFound({ key, candidates, chosen });
      onFound(chosen);
    },
  });

  // Another name or link for one source, when none of its candidates is the right one.
  const search = useMutation({
    mutationFn: async ({ source, query }: { source: SourceId; query: string }) =>
      repository.findCandidates(draft.goal, [source], query),
    onSuccess: ([answer]) => {
      if (answer !== undefined) {
        setFound(
          (old) =>
            old && {
              ...old,
              candidates: old.candidates.map((kept) =>
                kept.source === answer.source ? answer : kept,
              ),
            },
        );
      }
    },
  });

  return {
    find,
    search,
    current: found?.key === searchKey(draft) ? found : null,
    keep: (next: Found): void => {
      setFound(next);
    },
    forget: (): void => {
      find.reset();
      search.reset();
      setFound(null);
    },
  };
}

/** Whether the sources have answered, or nothing has to be asked of them first. */
function answered(spec: GoalSpec | undefined, current: Found | null): boolean {
  return spec !== undefined && (spec.subject === null || current !== null);
}

/** The price of exactly what would be queued now, or null. */
function priceOf(
  draft: Draft,
  spec: GoalSpec | undefined,
  chosen: Chosen,
  priced: Priced | null,
): readonly SourceCost[] | null {
  if (spec === undefined || priced === null) {
    return null;
  }
  const request = JSON.stringify(toRequest(draft, spec, chosen));
  return priced.request === request ? priced.costs : null;
}

function firstError(...errors: readonly (Error | null)[]): Error | null {
  return errors.find((error) => error !== null) ?? null;
}

/**
 * What the sources answer before a job is made: whom each one knows by the name, and what the
 * confirmed ones would cost. An answer counts only for the draft it was asked for.
 */
export function usePreview(draft: Draft, spec: GoalSpec | undefined, known: Chosen = {}) {
  const cost = usePrice(draft, spec);
  const names = useCandidates(draft, known, cost.priceFor);
  const { current } = names;
  const { candidates, chosen } = current ?? NOTHING;
  const ready = answered(spec, current);
  const costs = ready ? priceOf(draft, spec, chosen, cost.priced) : null;

  return {
    candidates,
    chosen,
    costs,
    /** Whether the sources have answered, so that a source may be left out. */
    ready,
    /** Whether an option has changed since the price was asked. */
    outdated: ready && cost.priced !== null && costs === null,
    busy: names.find.isPending || cost.price.isPending,
    searching: names.search.isPending,
    error: firstError(names.find.error, cost.price.error, names.search.error),
    run: (): void => {
      names.find.reset();
      names.search.reset();
      cost.price.reset();
      if (spec?.subject) {
        names.find.mutate(draft);
      } else {
        cost.priceFor({});
      }
    },
    choose: (source: SourceId, subject: Candidate): void => {
      if (current !== null) {
        const next = { ...current.chosen, [source]: subject };
        names.keep({ ...current, chosen: next });
        cost.priceFor(next);
      }
    },
    search: (source: SourceId, query: string): void => {
      names.search.mutate({ source, query });
    },
    clear: (): void => {
      names.forget();
      cost.forget();
    },
  };
}

export type Preview = ReturnType<typeof usePreview>;
