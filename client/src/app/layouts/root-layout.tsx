import { HeadContent, Link, Outlet } from '@tanstack/react-router';
import { lazy, Suspense } from 'react';
import type { ReactNode } from 'react';

import { LinkProvider } from '@/shared/lib/navigation';
import type { AppLinkProps } from '@/shared/lib/navigation';

// Devtools are tree-shaken from production builds.
const Devtools = import.meta.env.DEV ? lazy(() => import('./devtools')) : () => null;

// The paths come from the layers below as text; the router checks them when they are followed.
function renderLink({ to, search, ...rest }: AppLinkProps): ReactNode {
  return <Link to={to} search={search as never} {...rest} />;
}

/** Root of all routes; the application frame is drawn by `SessionGate`. */
export function RootLayout(): ReactNode {
  return (
    <>
      {/* React hoists the route's <title> into <head>. */}
      <HeadContent />
      <LinkProvider value={renderLink}>
        <Outlet />
      </LinkProvider>
      <Suspense>
        <Devtools />
      </Suspense>
    </>
  );
}
