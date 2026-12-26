import type { ReactNode } from 'react';

import { CoverageCell, EntryLink, formerWords, libraryWords } from '@/entities/collection';
import type { Entry, EntryKind, EntrySort, SourceId } from '@/entities/collection';
import { OwnMarks } from '@/entities/curation';
import { formatCount, formatDay, formatMoment } from '@/shared/lib/time';
import { DataTable, sourceName } from '@/shared/ui';
import type { DataTableColumn } from '@/shared/ui';

import { SOURCES } from '../model/search';

import styles from './entry-list.module.css';

const coverageOf = (entry: Entry, source: SourceId) =>
  entry.coverage.find((found) => found.source === source);

/** The name, with what a phone has no columns for. */
function Name({ kind, entry }: { readonly kind: EntryKind; readonly entry: Entry }): ReactNode {
  const { id, name, discogs_fetched_at } = entry.entry;
  return (
    <>
      <EntryLink kind={kind} id={id} className={styles.name}>
        {name}
      </EntryLink>{' '}
      <OwnMarks marks={entry.marks} />
      <span className={styles.phone}>
        {[
          libraryWords(entry.library),
          ...entry.entry.sources.map(sourceName),
          ...(discogs_fetched_at === null
            ? []
            : [`Discogs data of ${formatDay(discogs_fetched_at)}`]),
        ].join(' · ')}
      </span>
    </>
  );
}

function SourceCell({
  entry,
  source,
}: {
  readonly entry: Entry;
  readonly source: SourceId;
}): ReactNode {
  const coverage = coverageOf(entry, source);
  const fetched = source === 'discogs' ? entry.entry.discogs_fetched_at : null;
  return (
    <>
      {coverage !== undefined && <CoverageCell coverage={coverage} />}
      {fetched !== null && (
        <span className={styles.fetched}>
          data of <time dateTime={fetched}>{formatDay(fetched)}</time>
        </span>
      )}
    </>
  );
}

function LibraryCell({ entry }: { readonly entry: Entry }): ReactNode {
  const former = formerWords(entry.library);
  return (
    <>
      {libraryWords(entry.library)}
      {former !== null && <span className={styles.former}>{former}</span>}
    </>
  );
}

function columns(kind: EntryKind, sort: EntrySort): DataTableColumn<Entry>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      sorted: sort === 'name' ? 'ascending' : undefined,
      cell: (entry) => <Name kind={kind} entry={entry} />,
    },
    ...SOURCES.map((source): DataTableColumn<Entry> => ({
      id: source,
      header: sourceName(source),
      numeric: true,
      optional: true,
      cell: (entry) => <SourceCell entry={entry} source={source} />,
    })),
    {
      id: 'releases',
      header: 'Releases',
      numeric: true,
      sorted: sort === 'releases' ? 'descending' : undefined,
      cell: (entry) => formatCount(entry.releases),
    },
    {
      id: 'library',
      header: 'In my library',
      optional: true,
      cell: (entry) => <LibraryCell entry={entry} />,
    },
    {
      id: 'added',
      header: 'Added',
      numeric: true,
      optional: true,
      sorted: sort === 'added' ? 'descending' : undefined,
      cell: (entry) => <time dateTime={entry.added_at}>{formatMoment(entry.added_at)}</time>,
    },
  ];
}

/** The matrix of artists or labels against the sources. */
export function EntryTable({
  kind,
  sort,
  entries,
}: {
  readonly kind: EntryKind;
  readonly sort: EntrySort;
  readonly entries: readonly Entry[];
}): ReactNode {
  return (
    <DataTable
      label={kind === 'artist' ? 'Artists' : 'Labels'}
      columns={columns(kind, sort)}
      rows={entries}
      rowKey={(entry) => entry.entry.id ?? entry.entry.name}
    />
  );
}
