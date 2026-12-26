import { setupWorker } from 'msw/browser';

import { createHandlers } from '@/shared/mocks';

/** Starts the mock service worker; requests without a handler go to the network. */
export async function startMockWorker(baseUrl: string): Promise<void> {
  const worker = setupWorker(...createHandlers(baseUrl));
  await worker.start({ onUnhandledFrame: 'bypass', quiet: true });
}
