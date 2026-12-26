import type { ReactNode } from 'react';

import styles from './data-table.module.css';

export interface DataTableColumn<Row> {
  readonly id: string;
  readonly header: string;
  readonly cell: (row: Row) => ReactNode;
  /** Numbers and times go to the end, in the condensed face. */
  readonly numeric?: boolean | undefined;
  /** Set on the column the rows are ordered by. */
  readonly sorted?: 'ascending' | 'descending' | undefined;
  /** Left out on a phone, where another column has to say it. */
  readonly optional?: boolean | undefined;
}

export interface DataTableProps<Row> {
  /** Accessible name of the table. */
  readonly label: string;
  readonly columns: readonly DataTableColumn<Row>[];
  readonly rows: readonly Row[];
  readonly rowKey: (row: Row) => string | number;
}

/** Dense matrix of rows with aligned columns. A cell holds the link or the keys, not the row. */
export function DataTable<Row>({ label, columns, rows, rowKey }: DataTableProps<Row>): ReactNode {
  return (
    // Wider than a phone: it scrolls by itself, and the keyboard can scroll it.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a scrolling region must take the keyboard
    <div className={styles.scroll} role="region" aria-label={label} tabIndex={0}>
      <table className={styles.table} aria-label={label}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.id}
                scope="col"
                className={styles.head}
                data-numeric={column.numeric}
                data-optional={column.optional}
                aria-sort={column.sorted}
              >
                {column.header}
                {column.sorted !== undefined && (
                  <span aria-hidden="true">{column.sorted === 'ascending' ? ' ▲' : ' ▼'}</span>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)} className={styles.row}>
              {columns.map((column) => (
                <td
                  key={column.id}
                  className={styles.cell}
                  data-numeric={column.numeric}
                  data-optional={column.optional}
                >
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
