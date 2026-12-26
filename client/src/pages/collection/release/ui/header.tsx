import { Fragment } from 'react';
import type { ReactNode } from 'react';

import { DiscogsNote, EntryLink, RELEASE_TYPES } from '@/entities/collection';
import type { Edition, EntryKind, Named, ReleaseDetail } from '@/entities/collection';
import { ElsewhereLink, PlayButton } from '@/entities/playback';
import { formatCount, formatMoment } from '@/shared/lib/time';
import { Cover, sourceName } from '@/shared/ui';

import { bandcampUrl, playOfRelease } from '../model/play';

import styles from './release-page.module.css';

function Names({
  kind,
  found,
}: {
  readonly kind: EntryKind;
  readonly found: readonly Named[];
}): ReactNode {
  return found.map((entry, place) => (
    // Credits that name nobody share the null id.
    <Fragment key={entry.id ?? entry.name}>
      {place > 0 && ', '}
      <EntryLink kind={kind} id={entry.id} className={styles.inline}>
        {entry.name}
      </EntryLink>
    </Fragment>
  ));
}

/** The labels of the editions, each once. */
function labelsOf(editions: readonly Edition[]): Named[] {
  const found = new Map<number | string, Named>();
  for (const { labels } of editions) {
    for (const { label } of labels) {
      found.set(label.id ?? label.name, label);
    }
  }
  return [...found.values()];
}

function LabelsAndGuests({ detail }: { readonly detail: ReleaseDetail }): ReactNode {
  const labels = labelsOf(detail.editions);
  return (
    <>
      {labels.length > 0 && (
        <p>
          <span className={styles.note}>{labels.length === 1 ? 'Label ' : 'Labels '}</span>
          <Names kind="label" found={labels} />
        </p>
      )}
      {detail.appearances.length > 0 && (
        <p>
          <span className={styles.note}>Also heard on it </span>
          <Names kind="artist" found={detail.appearances} />
        </p>
      )}
    </>
  );
}

function Listen({ detail }: { readonly detail: ReleaseDetail }): ReactNode {
  const { release, editions } = detail;
  const request = playOfRelease(release.id, editions);
  if (request !== null) {
    return (
      <p>
        <PlayButton request={request} label={`Play ${release.title}`} size="md">
          Play
        </PlayButton>
      </p>
    );
  }
  const url = bandcampUrl(editions);
  return url === null ? null : (
    <p>
      <ElsewhereLink href={url} source="Bandcamp" className={styles.action} />
    </p>
  );
}

/** What the release is, whose, and where it is known from. */
export function ReleaseHeader({ detail }: { readonly detail: ReleaseDetail }): ReactNode {
  const { release, editions } = detail;
  const cover = editions.find((edition) => edition.cover_url !== null)?.cover_url ?? null;
  return (
    <div className={styles.header}>
      <Cover src={cover} of={release.title} size="lg" />
      <div className={styles.facts}>
        <p className={styles.note}>{RELEASE_TYPES[release.type]}</p>
        <h1>{release.title}</h1>
        {release.artists.length > 0 && (
          <p>
            <Names kind="artist" found={release.artists} />
          </p>
        )}
        <Listen detail={detail} />
        <DiscogsNote at={release.discogs_fetched_at} />
        <p className={styles.note}>
          {[
            release.year ?? 'year unknown',
            `${formatCount(release.editions)} ${release.editions === 1 ? 'edition' : 'editions'}`,
            release.sources.map(sourceName).join(', '),
          ].join(' · ')}
        </p>
        <LabelsAndGuests detail={detail} />
        {release.saved && <p>Saved in your library</p>}
        <p className={styles.note}>In the catalog since {formatMoment(release.added_at)}</p>
      </div>
    </div>
  );
}
