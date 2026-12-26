import { fileURLToPath } from 'node:url';

import babel from '@rolldown/plugin-babel';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import { msw } from 'msw/vite';
import { defineConfig, loadEnv } from 'vite';

import { escapeHtml } from './scripts/html.ts';
import { runtimeConfigPlugin } from './scripts/runtime-config.ts';
import { readSecurityHeaders } from './scripts/security-headers.ts';
import { APP_NAME } from './src/shared/config/app-name.ts';

export default defineConfig(({ mode }) => {
  // Backend of the dev server unless `APP_ENABLE_MOCKS=true`; it also plays the gateway for `/auth`.
  const apiProxyTarget =
    loadEnv(mode, process.cwd(), 'DEV_')['DEV_API_PROXY_TARGET'] ?? 'http://127.0.0.1:8040';

  return {
    // The E2E suite runs its own dev server beside `pnpm dev`; they must not share a dependency cache.
    cacheDir: mode === 'kit' ? 'node_modules/.vite-kit' : 'node_modules/.vite',
    plugins: [
      react(),
      // React Compiler memoization adds branches that distort test coverage; tests run uncompiled.
      mode === 'test' ? null : babel({ presets: [reactCompilerPreset()] }),
      runtimeConfigPlugin(),
      {
        name: 'app-name',
        transformIndexHtml: (html) => html.replaceAll('%APP_NAME%', escapeHtml(APP_NAME)),
      },
      // Serves and emits the MSW worker script; mocks start only when `APP_ENABLE_MOCKS` is true.
      msw({ mode: 'worker-only' }),
    ],
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    // `APP_*` values are read at runtime from `/config.js`, never baked into the bundle.
    envPrefix: 'VITE_',
    server: {
      host: '127.0.0.1',
      port: 8041,
      strictPort: true,
      proxy: { '^/(api|auth|live|ready)(/|$)': { target: apiProxyTarget, changeOrigin: true } },
    },
    // The production CSP and headers from the nginx snippet, so E2E sees CSP violations.
    preview: { port: 4173, strictPort: true, headers: readSecurityHeaders(), proxy: {} },
    build: {
      target: 'es2024',
      // The CSP allows fonts from files only, and small subsets would become `data:` URLs.
      assetsInlineLimit: 0,
      // Set to 'hidden' when an error tracker uploads source maps; the image build deletes them.
      sourcemap: false,
      rolldownOptions: {
        output: {
          // Long-lived vendor chunks keep their hash across application releases.
          codeSplitting: {
            groups: [
              { name: 'react', test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/ },
              { name: 'tanstack', test: /node_modules[\\/]@tanstack[\\/]/ },
            ],
          },
        },
      },
    },
  };
});
