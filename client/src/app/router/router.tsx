import type { RouterHistory } from '@tanstack/react-router';
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
  useNavigate,
  useParams,
  useRouteContext,
  useSearch,
} from '@tanstack/react-router';
import type { ReactNode } from 'react';

import type { Prefill } from '@/entities/collection';
import { SPOTIFY_CALLBACK_PATH } from '@/entities/spotify';
import { HomePage } from '@/pages/home';
import { NotFoundPage } from '@/pages/not-found';
import { APP_NAME } from '@/shared/config';
import { Spinner } from '@/shared/ui';
import { parseEntrySearch } from '@/widgets/entry-list';

import type { AppDependencies } from '../composition/dependencies';
import { RootLayout } from '../layouts/root-layout';
import { RouteError } from '../layouts/route-error';
import { SessionGate } from '../layouts/session-gate';

import {
  parseArtistSearch,
  parseLibrarySearch,
  parseMatchSearch,
  parsePrefillSearch,
  parseQuerySearch,
  parseRecordSearch,
  parseReleaseSearch,
  parseTracksSearch,
} from './search';

/** `head` option that sets the document title; the deepest matched route wins. */
const title = (page?: string) => () => ({
  meta: [{ title: page === undefined ? APP_NAME : `${page} · ${APP_NAME}` }],
});

/** Values available to route loaders and `beforeLoad`: the application dependencies. */
export type RouterContext = AppDependencies;

const rootRoute = createRootRouteWithContext<RouterContext>()({
  component: RootLayout,
  errorComponent: RouteError,
  // Shown for `notFound()` thrown by loaders; unknown URLs match `notFoundRoute` below.
  notFoundComponent: NotFoundPage,
  head: title(),
});

// Pathless: every page below it needs a session.
const sessionRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: 'session',
  component: SessionGate,
});

function useOpenJob(): (id: string) => void {
  const navigate = useNavigate();
  return (id) => {
    void navigate({ to: '/jobs/$jobId', params: { jobId: id } });
  };
}

const homeRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/',
  head: title('Dashboard'),
  component: function HomeRoute() {
    return <HomePage onOpenJob={useOpenJob()} />;
  },
});

const LazyQueuePage = lazyRouteComponent(() => import('@/pages/jobs/queue'), 'QueuePage');
const LazyJobPage = lazyRouteComponent(() => import('@/pages/jobs/job'), 'JobPage');

/** A route component that passes props to a lazy page; the router still loads it in advance. */
function lazyPage(
  { preload }: { preload?: (() => Promise<void> | undefined) | undefined },
  component: () => ReactNode,
) {
  return preload === undefined ? component : Object.assign(component, { preload });
}

const queueRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/jobs',
  head: title('Queue'),
  component: lazyPage(LazyQueuePage, function QueueRoute() {
    return <LazyQueuePage onOpenJob={useOpenJob()} />;
  }),
});

const jobRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/jobs/$jobId',
  head: title('Job'),
  component: lazyPage(LazyJobPage, function JobRoute() {
    const { jobId } = useParams({ from: '/session/jobs/$jobId' });
    return <LazyJobPage jobId={jobId} onOpenJob={useOpenJob()} />;
  }),
});

const LazyArtistsPage = lazyRouteComponent(
  () => import('@/pages/collection/artists'),
  'ArtistsPage',
);
const LazyArtistPage = lazyRouteComponent(() => import('@/pages/collection/artist'), 'ArtistPage');
const LazyLabelsPage = lazyRouteComponent(() => import('@/pages/collection/labels'), 'LabelsPage');
const LazyLabelPage = lazyRouteComponent(() => import('@/pages/collection/label'), 'LabelPage');
const LazySearchPage = lazyRouteComponent(() => import('@/pages/search'), 'SearchPage');
const LazyNewJobPage = lazyRouteComponent(() => import('@/pages/jobs/new-job'), 'NewJobPage');

// The titles name the kind of page only: a name of the catalog may come from Discogs.
const artistsRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/artists',
  head: title('Artists'),
  validateSearch: (raw: Record<string, unknown>) => parseEntrySearch('artist', raw),
  component: lazyPage(LazyArtistsPage, function ArtistsRoute() {
    const search = useSearch({ from: '/session/artists' });
    const navigate = useNavigate();
    return (
      <LazyArtistsPage
        search={search}
        onSearchChange={(next) => {
          void navigate({ to: '/artists', search: next, replace: true });
        }}
      />
    );
  }),
});

const labelsRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/labels',
  head: title('Labels'),
  validateSearch: (raw: Record<string, unknown>) => parseEntrySearch('label', raw),
  component: lazyPage(LazyLabelsPage, function LabelsRoute() {
    const search = useSearch({ from: '/session/labels' });
    const navigate = useNavigate();
    return (
      <LazyLabelsPage
        search={search}
        onSearchChange={(next) => {
          void navigate({ to: '/labels', search: next, replace: true });
        }}
      />
    );
  }),
});

const artistRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/artists/$artistId',
  head: title('Artist'),
  validateSearch: parseArtistSearch,
  component: lazyPage(LazyArtistPage, function ArtistRoute() {
    const { artistId } = useParams({ from: '/session/artists/$artistId' });
    const search = useSearch({ from: '/session/artists/$artistId' });
    const navigate = useNavigate();
    const show = (id: string, next: typeof search) => {
      void navigate({
        to: '/artists/$artistId',
        params: { artistId: id },
        search: next,
        replace: true,
      });
    };
    return (
      <LazyArtistPage
        key={artistId}
        artistId={Number(artistId)}
        recordKey={search.key}
        type={search.type}
        onTypeChange={(type) => {
          show(artistId, { ...search, type });
        }}
        onRecordKey={(key) => {
          show(artistId, { ...search, key });
        }}
        onMoved={(id) => {
          show(String(id), search);
        }}
      />
    );
  }),
});

const labelRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/labels/$labelId',
  head: title('Label'),
  validateSearch: parseRecordSearch,
  component: lazyPage(LazyLabelPage, function LabelRoute() {
    const { labelId } = useParams({ from: '/session/labels/$labelId' });
    const search = useSearch({ from: '/session/labels/$labelId' });
    const navigate = useNavigate();
    const show = (id: string, next: typeof search) => {
      void navigate({
        to: '/labels/$labelId',
        params: { labelId: id },
        search: next,
        replace: true,
      });
    };
    return (
      <LazyLabelPage
        key={labelId}
        labelId={Number(labelId)}
        recordKey={search.key}
        onRecordKey={(key) => {
          show(labelId, { key });
        }}
        onMoved={(id) => {
          show(String(id), search);
        }}
      />
    );
  }),
});

const searchRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/search',
  head: title('Search'),
  validateSearch: parseQuerySearch,
  component: lazyPage(LazySearchPage, function SearchRoute() {
    const { q = '' } = useSearch({ from: '/session/search' });
    const navigate = useNavigate();
    return (
      <LazySearchPage
        q={q}
        onSearch={(next) => {
          void navigate({
            to: '/search',
            search: next === '' ? {} : { q: next },
            replace: true,
          });
        }}
      />
    );
  }),
});

const LazyReleasesPage = lazyRouteComponent(
  () => import('@/pages/collection/releases'),
  'ReleasesPage',
);
const LazyReleasePage = lazyRouteComponent(
  () => import('@/pages/collection/release'),
  'ReleasePage',
);
const LazyTracksPage = lazyRouteComponent(() => import('@/pages/collection/tracks'), 'TracksPage');
const LazyTrackPage = lazyRouteComponent(() => import('@/pages/collection/track'), 'TrackPage');
const LazyLibraryPage = lazyRouteComponent(() => import('@/pages/library'), 'LibraryPage');
const LazyPlaylistPage = lazyRouteComponent(() => import('@/pages/playlist'), 'PlaylistPage');

const releasesRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/releases',
  head: title('Releases'),
  validateSearch: parseReleaseSearch,
  component: lazyPage(LazyReleasesPage, function ReleasesRoute() {
    const search = useSearch({ from: '/session/releases' });
    const navigate = useNavigate();
    return (
      <LazyReleasesPage
        search={search}
        onSearchChange={(next) => {
          void navigate({ to: '/releases', search: next, replace: true });
        }}
      />
    );
  }),
});

const releaseRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/releases/$releaseId',
  head: title('Release'),
  validateSearch: parseRecordSearch,
  component: lazyPage(LazyReleasePage, function ReleaseRoute() {
    const { releaseId } = useParams({ from: '/session/releases/$releaseId' });
    const search = useSearch({ from: '/session/releases/$releaseId' });
    const navigate = useNavigate();
    const show = (id: string, next: typeof search) => {
      void navigate({
        to: '/releases/$releaseId',
        params: { releaseId: id },
        search: next,
        replace: true,
      });
    };
    return (
      <LazyReleasePage
        key={releaseId}
        releaseId={Number(releaseId)}
        recordKey={search.key}
        onRecordKey={(key) => {
          show(releaseId, { key });
        }}
        onMoved={(id) => {
          show(String(id), search);
        }}
      />
    );
  }),
});

const tracksRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/tracks',
  head: title('Tracks'),
  validateSearch: parseTracksSearch,
  component: lazyPage(LazyTracksPage, function TracksRoute() {
    const search = useSearch({ from: '/session/tracks' });
    const navigate = useNavigate();
    return (
      <LazyTracksPage
        search={search}
        onSearchChange={(next) => {
          void navigate({ to: '/tracks', search: next, replace: true });
        }}
      />
    );
  }),
});

const trackRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/tracks/$trackId',
  head: title('Track'),
  component: lazyPage(LazyTrackPage, function TrackRoute() {
    const { trackId } = useParams({ from: '/session/tracks/$trackId' });
    return <LazyTrackPage key={trackId} trackId={Number(trackId)} />;
  }),
});

const libraryRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/library',
  head: title('My library'),
  validateSearch: parseLibrarySearch,
  component: lazyPage(LazyLibraryPage, function LibraryRoute() {
    const { view = 'artists' } = useSearch({ from: '/session/library' });
    const navigate = useNavigate();
    return (
      <LazyLibraryPage
        view={view}
        onViewChange={(next) => {
          void navigate({
            to: '/library',
            search: next === 'artists' ? {} : { view: next },
            replace: true,
          });
        }}
      />
    );
  }),
});

const playlistRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/library/playlists/$playlistId',
  head: title('Playlist'),
  component: lazyPage(LazyPlaylistPage, function PlaylistRoute() {
    const { playlistId } = useParams({ from: '/session/library/playlists/$playlistId' });
    return <LazyPlaylistPage key={playlistId} playlistId={playlistId} />;
  }),
});

const LazyMatchesPage = lazyRouteComponent(() => import('@/pages/matches'), 'MatchesPage');
const LazyMarkedPage = lazyRouteComponent(() => import('@/pages/marked'), 'MarkedPage');

const matchesRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/matches',
  head: title('Matches'),
  validateSearch: parseMatchSearch,
  component: lazyPage(LazyMatchesPage, function MatchesRoute() {
    const { kind } = useSearch({ from: '/session/matches' });
    const navigate = useNavigate();
    return (
      <LazyMatchesPage
        kind={kind}
        onKindChange={(next) => {
          void navigate({
            to: '/matches',
            search: next === undefined ? {} : { kind: next },
            replace: true,
          });
        }}
      />
    );
  }),
});

const markedRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/marked',
  head: title('Tags and favourites'),
  component: LazyMarkedPage,
});

const newJobRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/jobs/new',
  head: title('New job'),
  validateSearch: parsePrefillSearch,
  component: lazyPage(LazyNewJobPage, function NewJobRoute() {
    const search = useSearch({ from: '/session/jobs/new' });
    const openJob = useOpenJob();
    return (
      <LazyNewJobPage
        prefill={search.goal === undefined ? undefined : (search as Prefill)}
        onCreated={openJob}
      />
    );
  }),
});

const LazySettingsPage = lazyRouteComponent(() => import('@/pages/settings'), 'SettingsPage');
const LazyStatisticsPage = lazyRouteComponent(() => import('@/pages/statistics'), 'StatisticsPage');
const LazySpotifyCallbackPage = lazyRouteComponent(
  () => import('@/pages/spotify-callback'),
  'SpotifyCallbackPage',
);

const settingsRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/settings',
  head: title('Settings'),
  component: LazySettingsPage,
});

const statisticsRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/statistics',
  head: title('Statistics'),
  component: LazyStatisticsPage,
});

const spotifyCallbackRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: SPOTIFY_CALLBACK_PATH,
  head: title('Spotify login'),
  component: lazyPage(LazySpotifyCallbackPage, function SpotifyCallbackRoute() {
    const { spotifyReturn } = useRouteContext({ from: '/session/spotify/callback' });
    return <LazySpotifyCallbackPage sent={spotifyReturn} />;
  }),
});

// Component samples; the condition also keeps their chunk out of production builds.
const kitRoutes = import.meta.env.DEV
  ? [
      createRoute({
        getParentRoute: () => sessionRoute,
        path: '/_kit',
        head: title('Components'),
        component: lazyRouteComponent(() => import('@/pages/kit'), 'KitPage'),
      }),
    ]
  : [];

const notFoundRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '$',
  head: title('Page not found'),
  component: NotFoundPage,
});

const routeTree = rootRoute.addChildren([
  sessionRoute.addChildren([
    homeRoute,
    searchRoute,
    artistsRoute,
    artistRoute,
    labelsRoute,
    labelRoute,
    releasesRoute,
    releaseRoute,
    tracksRoute,
    trackRoute,
    libraryRoute,
    playlistRoute,
    matchesRoute,
    markedRoute,
    statisticsRoute,
    settingsRoute,
    spotifyCallbackRoute,
    queueRoute,
    newJobRoute,
    jobRoute,
    notFoundRoute,
    ...kitRoutes,
  ]),
]);

/** Creates the application router; tests pass a memory history. */
export function createAppRouter(context: RouterContext, history?: RouterHistory) {
  return createRouter({
    routeTree,
    context,
    defaultPreload: 'intent',
    defaultPendingComponent: () => <Spinner label="Loading page" />,
    scrollRestoration: true,
    ...(history === undefined ? {} : { history }),
  });
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
