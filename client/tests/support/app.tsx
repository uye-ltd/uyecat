import { createMemoryHistory } from '@tanstack/react-router';
import { render } from '@testing-library/react';

import { App } from '@/app/app';
import { createDependencies } from '@/app/composition/dependencies';
import type { AppDependencies } from '@/app/composition/dependencies';
import { createNoopLogger } from '@/shared/lib/logger';
import { createHandlers } from '@/shared/mocks';

import { server } from './msw';

// The page origin of the test environment, so that no request is cross-origin.
export const TEST_API = 'http://localhost:3000';

/** The ports of the application over a mock server of their own. */
export function mockDependencies(): AppDependencies {
  server.use(...createHandlers(TEST_API));
  const real = createDependencies(
    { apiBaseUrl: TEST_API, enableMocks: false, logLevel: 'error', logFormat: 'json' },
    createNoopLogger(),
  );
  real.queryClient.setDefaultOptions({ queries: { retry: false } });
  return real;
}

/** The application at `path`; handlers passed to `server.use` after `mockDependencies` win. */
export function renderApp(path: string, dependencies = mockDependencies()): AppDependencies {
  render(
    <App dependencies={dependencies} history={createMemoryHistory({ initialEntries: [path] })} />,
  );
  return dependencies;
}
