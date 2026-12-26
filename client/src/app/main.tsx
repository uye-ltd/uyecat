import '@fontsource/ibm-plex-sans/400.css';
import '@fontsource/ibm-plex-sans/600.css';
import '@fontsource/ibm-plex-sans-condensed/400.css';
import '@fontsource/ibm-plex-sans-condensed/600.css';
import '@fontsource/ibm-plex-sans-condensed/700.css';

import './styles/global.css';

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { readAppConfig } from '@/shared/config';
import { createLogger } from '@/shared/lib/logger';
import { applyStoredTheme } from '@/shared/lib/theme';

import { App } from './app';
import { createDependencies } from './composition/dependencies';

async function bootstrap(container: HTMLElement): Promise<void> {
  applyStoredTheme();
  const config = readAppConfig();
  const logger = createLogger({ level: config.logLevel, format: config.logFormat });

  if (config.enableMocks) {
    const { startMockWorker } = await import('@/shared/mock-worker');
    await startMockWorker(config.apiBaseUrl);
    logger.warn('API mocks are enabled');
  }

  createRoot(container, {
    onUncaughtError: (error, info) => {
      logger.error('Uncaught render error', { error, componentStack: info.componentStack });
    },
    onRecoverableError: (error, info) => {
      logger.warn('Recoverable render error', { error, componentStack: info.componentStack });
    },
  }).render(
    <StrictMode>
      <App dependencies={createDependencies(config, logger)} />
    </StrictMode>,
  );
}

const container = document.getElementById('root');
if (container === null) {
  throw new Error('Missing #root element');
}
bootstrap(container).catch((error: unknown) => {
  // Startup failed before the logger existed (e.g. invalid /config.js); show it on the page.
  container.textContent = error instanceof Error ? error.message : String(error);
  throw error;
});
