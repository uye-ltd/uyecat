import type { RouterHistory } from '@tanstack/react-router';
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
  useNavigate,
  useParams,
} from '@tanstack/react-router';
import type { ReactNode } from 'react';

import { HomePage } from '@/pages/home';
import { NotFoundPage } from '@/pages/not-found';
import { APP_NAME } from '@/shared/config';
import { Spinner } from '@/shared/ui';

import type { AppDependencies } from '../composition/dependencies';
import { RootLayout } from '../layouts/root-layout';
import { RouteError } from '../layouts/route-error';
import { SessionGate } from '../layouts/session-gate';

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

const LazyQueuePage = lazyRouteComponent(() => import('@/pages/queue'), 'QueuePage');
const LazyJobPage = lazyRouteComponent(() => import('@/pages/job'), 'JobPage');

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
  sessionRoute.addChildren([homeRoute, queueRoute, jobRoute, notFoundRoute, ...kitRoutes]),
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
