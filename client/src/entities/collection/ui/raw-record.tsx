import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { formatBytes, formatMoment } from '@/shared/lib/time';
import { Button, Dialog, QueryView, useToast } from '@/shared/ui';

import type { RawRecord, RecordKind } from '../model/collection';
import { collectionQueries } from '../model/queries';
import { useCollectionRepository } from '../model/repository-context';

import styles from './raw-record.module.css';

function Response({
  found,
  discogs,
}: {
  readonly found: RawRecord;
  readonly discogs: boolean;
}): ReactNode {
  const toast = useToast();
  const text = found.truncated ? null : JSON.stringify(found.data, null, 2);
  const copy = async (json: string) => {
    try {
      await navigator.clipboard.writeText(json);
      toast({ title: 'JSON copied' });
    } catch {
      toast({ title: 'Could not copy', description: 'Select the text and copy it by hand.' });
    }
  };
  return (
    <section className={styles.response} aria-label={found.endpoint}>
      <h3>{found.endpoint}</h3>
      <p className={styles.note}>
        {discogs ? 'Discogs data fetched' : 'Fetched'} {formatMoment(found.fetched_at)},{' '}
        {formatBytes(found.size)}
      </p>
      {text === null ? (
        <p>This response is too large to show.</p>
      ) : (
        <>
          <Button
            size="sm"
            aria-label={`Copy JSON of ${found.endpoint}`}
            onClick={() => {
              void copy(text);
            }}
          >
            Copy JSON
          </Button>
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a scrolling region must take the keyboard */}
          <pre className={styles.json} tabIndex={0}>
            {text}
          </pre>
        </>
      )}
    </section>
  );
}

function Responses({
  kind,
  recordKey,
}: {
  readonly kind: RecordKind;
  readonly recordKey: string;
}): ReactNode {
  const found = useQuery(collectionQueries.raw(useCollectionRepository(), kind, recordKey));
  return (
    <QueryView query={found} loading="Loading the record" failure="Could not load the record">
      {(items) =>
        items.length === 0 ? (
          <p>No response of the source is stored for this record.</p>
        ) : (
          items.map((item) => (
            <Response key={item.endpoint} found={item} discogs={recordKey.startsWith('discogs:')} />
          ))
        )
      }
    </QueryView>
  );
}

/** The key that shows what a source answered about one record, read only when asked for. */
export function RawRecordButton({
  kind,
  recordKey,
  name,
}: {
  readonly kind: RecordKind;
  readonly recordKey: string;
  readonly name: string;
}): ReactNode {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        size="sm"
        aria-label={`Raw JSON of ${recordKey}`}
        onClick={() => {
          setOpen(true);
        }}
      >
        Raw JSON
      </Button>
      <Dialog open={open} onOpenChange={setOpen} wide title={`Stored record of ${name}`}>
        <p className={styles.note}>{recordKey}</p>
        <Responses kind={kind} recordKey={recordKey} />
      </Dialog>
    </>
  );
}
