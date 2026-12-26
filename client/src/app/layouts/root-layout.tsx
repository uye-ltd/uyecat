import { HeadContent, Outlet } from '@tanstack/react-router';
import { lazy, Suspense } from 'react';
import type { ReactNode } from 'react';

// Devtools are tree-shaken from production builds.
const Devtools = import.meta.env.DEV ? lazy(() => import('./devtools')) : () => null;

/** Root of all routes; the application frame is drawn by `SessionGate`. */
export function RootLayout(): ReactNode {
  return (
    <>
      {/* React hoists the route's <title> into <head>. */}
      <HeadContent />
      <Outlet />
      <Suspense>
        <Devtools />
      </Suspense>
    </>
  );
}
