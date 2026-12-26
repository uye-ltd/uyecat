import { fileURLToPath } from 'node:url';

import { defineConfig, mergeConfig } from 'vitest/config';

import viteConfig from './vite.config.ts';

export default defineConfig((env) =>
  mergeConfig(viteConfig(env), {
    resolve: {
      alias: { '@tests': fileURLToPath(new URL('./tests', import.meta.url)) },
    },
    test: {
      environment: 'happy-dom',
      include: ['tests/{unit,scripts}/**/*.test.{ts,tsx}'],
      setupFiles: ['./tests/support/setup.ts'],
      sequence: { shuffle: true },
      restoreMocks: true,
      unstubEnvs: true,
      unstubGlobals: true,
      testTimeout: 10_000,
      css: { modules: { classNameStrategy: 'non-scoped' } },
      coverage: {
        provider: 'v8',
        include: ['src/**/*.{ts,tsx}', 'scripts/**/*.ts'],
        exclude: [
          'src/**/*.d.css.ts',
          'src/app/main.tsx',
          'src/shared/api/generated/**',
          // Browser-only; exercised by the E2E suite.
          'src/shared/mock-worker/**',
          // CLI entry points; their logic lives in tested modules.
          'scripts/check-*.ts',
        ],
        thresholds: { lines: 90, branches: 90, functions: 90, statements: 90 },
      },
    },
  }),
);
