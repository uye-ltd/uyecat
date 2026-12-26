import * as z from 'zod';

import { appConfigSchema } from './schema';
import type { AppConfig } from './schema';

/** Raised when the runtime configuration does not match the schema. */
export class InvalidConfigError extends Error {
  override readonly name = 'InvalidConfigError';
}

const toCamelCase = (key: string): string =>
  key.toLowerCase().replaceAll(/_([a-z0-9])/g, (_match, char: string) => char.toUpperCase());

/** Validates raw runtime configuration, by default the one written by `/config.js`. */
export function readAppConfig(raw: unknown = window.__APP_CONFIG__): AppConfig {
  if (raw === undefined) {
    throw new InvalidConfigError('Runtime configuration is missing: /config.js did not load');
  }
  const result = appConfigSchema.safeParse(raw);
  if (!result.success) {
    throw new InvalidConfigError(
      `Invalid runtime configuration:\n${z.prettifyError(result.error)}`,
    );
  }
  const values = { ...result.data, API_BASE_URL: result.data.API_BASE_URL.replace(/\/+$/, '') };
  // The keys follow `CamelCase` in the `AppConfig` type.
  return Object.fromEntries(
    Object.entries(values).map(([key, value]) => [toCamelCase(key), value]),
  ) as AppConfig;
}
