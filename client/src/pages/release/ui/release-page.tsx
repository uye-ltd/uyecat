import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import {
  collectionQueries,
  MissingRecord,
  ProvenancePanel,
  useCollectionRepository,
  useLasting,
} from '@/entities/collection';
import type { ReleaseDetail, SourceRecord } from '@/entities/collection';
import { UnlinkRecord } from '@/features/unlink-record';
import { formatCount } from '@/shared/lib/time';
import { Panel, QueryView, Spinner } from '@/shared/ui';
import { OwnData } from '@/widgets/own-data';

import { EditionItem } from './edition';
import { ReleaseHeader } from './header';

import styles from './release-page.module.css';

/** A record of the release as a work, to find it again by after a rebuild. */
const lastingKey = ({ links }: ReleaseDetail) =>
  links.find((link) => link.kind === 'group' && link.status !== 'pending')?.key;

const describe = ({ kind }: SourceRecord) =>
  kind === 'group' ? 'Record of the release as a work' : 'Record of one edition';

function LinkActions({ link }: { readonly link: SourceRecord }): ReactNode {
  if (link.status === 'pending') {
    return null;
  }
  if (link.decide === null) {
    return (
      <p className={styles.note}>
        Cannot be unlinked: the release started from this record, so it was matched with nothing.
      </p>
    );
  }
  return (
    <UnlinkRecord
      pair={link.decide}
      name={link.name === '' ? link.key : link.name}
      linked={link.status === 'confirmed' ? 'confirmed' : 'auto'}
    />
  );
}

function Release({ detail }: { readonly detail: ReleaseDetail }): ReactNode {
  const { release, editions, links } = detail;
  return (
    <>
      <ReleaseHeader detail={detail} />
      <OwnData kind="group" id={release.id} />
      <div className={styles.grid}>
        <div className={styles.column}>
          <Panel title="Editions" aside={formatCount(release.editions)}>
            {editions.length < release.editions && (
              <p className={styles.more}>The first {formatCount(editions.length)} by year.</p>
            )}
            {editions.map((edition, place) => (
              <EditionItem
                key={edition.id}
                edition={edition}
                release={release}
                opened={place === 0}
              />
            ))}
          </Panel>
        </div>
        <div className={styles.column}>
          <ProvenancePanel
            title="Why these records are one release"
            records={links}
            describe={describe}
            actions={(link) => <LinkActions link={link} />}
          />
        </div>
      </div>
    </>
  );
}

/** One release with every edition the sources have of it. */
export function ReleasePage({
  releaseId,
  recordKey,
  onRecordKey,
  onMoved,
}: {
  readonly releaseId: number;
  readonly recordKey: string | undefined;
  readonly onRecordKey: (key: string) => void;
  readonly onMoved: (id: number) => void;
}): ReactNode {
  const release = useQuery(collectionQueries.release(useCollectionRepository(), releaseId));
  const { gone, looking } = useLasting({
    kind: 'group',
    id: releaseId,
    query: release,
    keyOf: lastingKey,
    recordKey,
    onRecordKey,
    onMoved,
  });
  if (looking) {
    return <Spinner label="Looking for the release" />;
  }
  if (gone) {
    return <MissingRecord what="release" />;
  }
  return (
    <QueryView query={release} loading="Loading the release" failure="Could not load the release">
      {(detail) => <Release detail={detail} />}
    </QueryView>
  );
}
