import type { RouterHistory } from '@tanstack/react-router';
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
} from '@tanstack/react-router';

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

const homeRoute = createRoute({
  getParentRoute: () => sessionRoute,
  path: '/',
  head: title('Dashboard'),
  component: HomePage,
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
  sessionRoute.addChildren([homeRoute, notFoundRoute, ...kitRoutes]),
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
