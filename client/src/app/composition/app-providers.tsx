import { QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { CollectionRepositoryProvider } from '@/entities/collection';
import { CurationRepositoryProvider } from '@/entities/curation';
import { JobRepositoryProvider } from '@/entities/job';
import { LibraryRepositoryProvider } from '@/entities/library';
import { MatchRepositoryProvider } from '@/entities/match';
import { OverviewRepositoryProvider } from '@/entities/overview';
import { PlayerProvider } from '@/entities/playback';
import { SettingsRepositoryProvider } from '@/entities/scan-setting';
import { SessionRepositoryProvider } from '@/entities/session';
import { SpotifyRepositoryProvider } from '@/entities/spotify';
import { LoggerProvider } from '@/shared/lib/logger';
import { UiProvider } from '@/shared/ui';

import type { AppDependencies } from './dependencies';

/** Provides application dependencies to the component tree. */
export function AppProviders({
  dependencies,
  children,
}: {
  readonly dependencies: AppDependencies;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <QueryClientProvider client={dependencies.queryClient}>
      <LoggerProvider value={dependencies.logger}>
        <SessionRepositoryProvider value={dependencies.sessionRepository}>
          <OverviewRepositoryProvider value={dependencies.overviewRepository}>
            <JobRepositoryProvider value={dependencies.jobRepository}>
              <CollectionRepositoryProvider value={dependencies.collectionRepository}>
                <LibraryRepositoryProvider value={dependencies.libraryRepository}>
                  <MatchRepositoryProvider value={dependencies.matchRepository}>
                    <CurationRepositoryProvider value={dependencies.curationRepository}>
                      <SettingsRepositoryProvider value={dependencies.settingsRepository}>
                        <SpotifyRepositoryProvider value={dependencies.spotifyRepository}>
                          <PlayerProvider value={dependencies.player}>
                            <UiProvider>{children}</UiProvider>
                          </PlayerProvider>
                        </SpotifyRepositoryProvider>
                      </SettingsRepositoryProvider>
                    </CurationRepositoryProvider>
                  </MatchRepositoryProvider>
                </LibraryRepositoryProvider>
              </CollectionRepositoryProvider>
            </JobRepositoryProvider>
          </OverviewRepositoryProvider>
        </SessionRepositoryProvider>
      </LoggerProvider>
    </QueryClientProvider>
  );
}
