import type { Plugin } from 'vite';
import { loadEnv } from 'vite';

import { appConfigSchema } from '../src/shared/config/schema.ts';

export const ENV_PREFIX = 'APP_';

// Only settings declared in the schema reach the browser; other `APP_*` variables stay private.
const CONFIG_KEYS = Object.keys(appConfigSchema.shape).sort();

/** Builds the `config.js` body that exposes the schema's `APP_*` settings to the browser without the prefix. */
export function renderRuntimeConfig(env: Record<string, string | undefined>): string {
  const values: Record<string, string> = {};
  for (const key of CONFIG_KEYS) {
    const value = env[`${ENV_PREFIX}${key}`];
    if (value !== undefined) {
      values[key] = value;
    }
  }
  // Escape `<` so a value cannot close the surrounding script element.
  const json = JSON.stringify(values).replaceAll('<', '\\u003c');
  return `window.__APP_CONFIG__ = ${json};\n`;
}

/**
 * Serves `/config.js` from the schema's `APP_*` settings in `.env` files and the process environment for the
 * dev and preview servers. The production image
 * writes the same file from the container environment at startup.
 */
export function runtimeConfigPlugin(): Plugin {
  let body = '';
  const serve = (
    _req: unknown,
    res: { setHeader: (name: string, value: string) => void; end: (chunk: string) => void },
  ): void => {
    res.setHeader('Content-Type', 'text/javascript; charset=utf-8');
    res.setHeader('Cache-Control', 'no-store');
    res.end(body);
  };
  return {
    name: 'app-runtime-config',
    configResolved(config) {
      const env = loadEnv(config.mode, config.envDir || process.cwd(), ENV_PREFIX);
      body = renderRuntimeConfig(env);
    },
    configureServer(server) {
      server.middlewares.use('/config.js', serve);
    },
    configurePreviewServer(server) {
      server.middlewares.use('/config.js', serve);
    },
  };
}
