import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { libraryQueries, useLibraryRepository } from '@/entities/library';
import { Panel, Tabs } from '@/shared/ui';

import { LIBRARY_VIEWS } from '../model/view';
import type { LibraryView } from '../model/view';

import { LibraryList } from './lists';
import { Summary } from './summary';

import styles from './library-page.module.css';

const WORDS: Readonly<Record<LibraryView, string>> = {
  artists: 'Followed',
  albums: 'Albums',
  tracks: 'Tracks',
  playlists: 'Playlists',
};

const FORMER = {
  artists: 'former_followed_artists',
  albums: 'former_saved_albums',
  tracks: 'former_saved_tracks',
  playlists: 'former_playlists',
} as const;

/** The Spotify library as the scans have collected it. */
export function LibraryPage({
  view,
  onViewChange,
}: {
  readonly view: LibraryView;
  readonly onViewChange: (view: LibraryView) => void;
}): ReactNode {
  const summary = useQuery(libraryQueries.summary(useLibraryRepository())).data;
  return (
    <>
      <h1>My library</h1>
      <div className={styles.page}>
        <Summary />
        <Panel title="In the library">
          <Tabs
            label="Lists of the library"
            value={view}
            onValueChange={(value) => {
              onViewChange(LIBRARY_VIEWS.find((found) => found === value) ?? 'artists');
            }}
            items={LIBRARY_VIEWS.map((found) => ({
              value: found,
              label: WORDS[found],
              content: <LibraryList view={found} former={summary?.[FORMER[found]] ?? 0} />,
            }))}
          />
        </Panel>
      </div>
    </>
  );
}
