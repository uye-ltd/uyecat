import * as z from 'zod';

const API_ORIGIN = /^https?:\/\/(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::([0-9]+))?\/?$/;

// Empty or an origin with a port in 1–65535, as in nginx/entrypoint.d/16-runtime-config.envsh:
// the value goes into the CSP.
function isApiOrigin(value: string): boolean {
  if (value === '') {
    return true;
  }
  const match = API_ORIGIN.exec(value);
  if (!match) {
    return false;
  }
  const port = match[1] === undefined ? undefined : Number(match[1]);
  return port === undefined || (port >= 1 && port <= 65535);
}

/**
 * Runtime configuration read from `window.__APP_CONFIG__`. Keys are `APP_*` environment variables
 * without the prefix; only these keys are published, and values arrive as strings.
 */
export const appConfigSchema = z.object({
  API_BASE_URL: z
    .string()
    .refine(
      isApiOrigin,
      'Expected an http(s) origin with a port in 1–65535 and no path, query, or fragment',
    )
    .default('')
    .describe(
      'Origin of the backend API without a path, for example `https://api.example.com`; empty uses the page origin',
    ),
  LOG_LEVEL: z
    .enum(['debug', 'info', 'warn', 'error', 'silent'])
    .default('info')
    .describe('Minimum level written by the browser logger'),
  LOG_FORMAT: z
    .enum(['console', 'json'])
    .default('console')
    .describe('Readable console output or one JSON object per entry'),
  ENABLE_MOCKS: z
    .stringbool()
    .default(false)
    .describe('Serve the API from MSW mocks in the browser'),
});

/** `API_BASE_URL` → `apiBaseUrl`. */
type CamelCase<Key extends string> = Key extends `${infer Head}_${infer Tail}`
  ? `${Lowercase<Head>}${Capitalize<CamelCase<Tail>>}`
  : Lowercase<Key>;

type RawAppConfig = z.output<typeof appConfigSchema>;

/** Validated runtime configuration: the schema output with camelCase keys. */
export type AppConfig = {
  readonly [Key in keyof RawAppConfig as CamelCase<Key>]: RawAppConfig[Key];
};
