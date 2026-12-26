import type { ReactNode } from 'react';

import type { CollectionSize } from '@/entities/collection';
import { formatBytes, formatCount } from '@/shared/lib/time';
import { DataTable, sourceName } from '@/shared/ui';
import type { DataTableColumn } from '@/shared/ui';

import styles from './statistics-page.module.css';

interface Entry {
  readonly name: string;
  readonly count: number;
  readonly added: CollectionSize['added']['artist'];
}

/** What a kind of entry is called; a release is a `group` of editions to the API. */
const KINDS = [
  ['artist', 'Artists'],
  ['label', 'Labels'],
  ['group', 'Releases'],
  ['release', 'Editions'],
] as const;

const lately = (count: number | undefined): string =>
  count === undefined ? '–' : formatCount(count);

const ENTRY_COLUMNS: readonly DataTableColumn<Entry>[] = [
  { id: 'name', header: 'Kind', cell: ({ name }) => <b>{name}</b> },
  { id: 'count', header: 'Listed', numeric: true, cell: ({ count }) => formatCount(count) },
  {
    id: 'week',
    header: 'New in 7 days',
    numeric: true,
    cell: ({ added }) => lately(added?.last_7_days),
  },
  {
    id: 'month',
    header: 'New in 30 days',
    numeric: true,
    cell: ({ added }) => lately(added?.last_30_days),
  },
];

/** What the catalog lists, and how much of it is new. */
export function Entries({
  size: { entries, added },
}: {
  readonly size: CollectionSize;
}): ReactNode {
  const rows: readonly Entry[] = [
    { name: 'Artists', count: entries.artists, added: added.artist },
    { name: 'Labels', count: entries.labels, added: added.label },
    { name: 'Releases', count: entries.releases, added: added.group },
    { name: 'Tracks', count: entries.tracks, added: undefined },
  ];
  return (
    <DataTable
      label="Entries of the catalog"
      columns={ENTRY_COLUMNS}
      rows={rows}
      rowKey={({ name }) => name}
    />
  );
}

interface Kind {
  readonly name: string;
  readonly found: NonNullable<CollectionSize['records']['artist']>;
}

const SOURCES = ['spotify', 'discogs', 'bandcamp'] as const;

const RECORD_COLUMNS: readonly DataTableColumn<Kind>[] = [
  { id: 'name', header: 'Kind', cell: ({ name }) => <b>{name}</b> },
  ...SOURCES.map((source) => ({
    id: source,
    header: sourceName(source),
    numeric: true,
    cell: ({ found }: Kind) => formatCount(found[source] ?? 0),
  })),
];

/** Records of each source the catalog is made of, exact. */
export function Records({ size: { records } }: { readonly size: CollectionSize }): ReactNode {
  const rows = KINDS.flatMap(([kind, name]) => {
    const found = records[kind];
    return found === undefined ? [] : [{ name, found }];
  });
  return rows.length === 0 ? (
    <p className={styles.note}>The catalog has no records yet.</p>
  ) : (
    <DataTable
      label="Records by kind and source"
      columns={RECORD_COLUMNS}
      rows={rows}
      rowKey={({ name }) => name}
    />
  );
}

type Table = CollectionSize['tables'][number];

const estimate = (rows: number | null): string =>
  rows === null ? 'not counted' : `≈ ${formatCount(rows)}`;

const SCHEMA_COLUMNS: readonly DataTableColumn<CollectionSize['schemas'][number]>[] = [
  { id: 'name', header: 'Part', cell: ({ name }) => <b>{name}</b> },
  { id: 'rows', header: 'Rows', numeric: true, cell: ({ rows }) => estimate(rows) },
  { id: 'bytes', header: 'Size', numeric: true, cell: ({ bytes }) => formatBytes(bytes) },
];

const TABLE_COLUMNS: readonly DataTableColumn<Table>[] = [
  { id: 'name', header: 'Table', cell: ({ schema, name }) => `${schema}.${name}` },
  { id: 'rows', header: 'Rows', numeric: true, cell: ({ rows }) => estimate(rows) },
  { id: 'bytes', header: 'Size', numeric: true, cell: ({ bytes }) => formatBytes(bytes) },
];

/** The size on disk, exact, and the rows the database estimates. */
export function DatabaseSize({ size }: { readonly size: CollectionSize }): ReactNode {
  const { database_bytes, schemas, tables } = size;
  return (
    <>
      <p className={styles.note}>
        {formatBytes(database_bytes)} in all. Numbers of rows marked ≈ are estimates of the
        database; sizes include indexes.
      </p>
      <DataTable
        label="Size by part"
        columns={SCHEMA_COLUMNS}
        rows={schemas}
        rowKey={({ name }) => name}
      />
      <details>
        <summary className={styles.note}>All tables</summary>
        <DataTable
          label="Size by table"
          columns={TABLE_COLUMNS}
          rows={tables}
          rowKey={({ schema, name }) => `${schema}.${name}`}
        />
      </details>
    </>
  );
}
