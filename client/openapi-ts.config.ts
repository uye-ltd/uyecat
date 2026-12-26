import { defineConfig } from '@hey-api/openapi-ts';
import type { UserConfig } from '@hey-api/openapi-ts';

/** Generator settings, also used by `pnpm api:check` with a temporary output directory. */
export const apiClientConfig = {
  input: './openapi/openapi.json',
  output: { path: './src/shared/api/generated' },
  plugins: [
    '@hey-api/client-fetch',
    '@hey-api/typescript',
    'zod',
    { name: '@hey-api/sdk', validator: true },
  ],
} satisfies UserConfig;

export default defineConfig(apiClientConfig);
