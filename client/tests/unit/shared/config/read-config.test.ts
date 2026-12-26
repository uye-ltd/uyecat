import { describe, expect, expectTypeOf, it } from 'vitest';

import { InvalidConfigError, readAppConfig } from '@/shared/config/read-config';
import type { AppConfig } from '@/shared/config/schema';

describe('readAppConfig', () => {
  it('uses defaults for missing values', () => {
    expect(readAppConfig({})).toEqual({
      apiBaseUrl: '',
      logLevel: 'info',
      logFormat: 'console',
      enableMocks: false,
    });
  });

  it('derives camelCase keys from the schema', () => {
    expect(Object.keys(readAppConfig({})).sort()).toEqual([
      'apiBaseUrl',
      'enableMocks',
      'logFormat',
      'logLevel',
    ]);
    expectTypeOf<AppConfig>().toEqualTypeOf<{
      readonly apiBaseUrl: string;
      readonly logLevel: 'debug' | 'info' | 'warn' | 'error' | 'silent';
      readonly logFormat: 'console' | 'json';
      readonly enableMocks: boolean;
    }>();
  });

  it('rejects a missing global, as when /config.js did not load', () => {
    expect(() => readAppConfig(undefined)).toThrow(/config\.js did not load/);
  });

  it('reads the global written by config.js', () => {
    window.__APP_CONFIG__ = { LOG_LEVEL: 'debug' };
    try {
      expect(readAppConfig().logLevel).toBe('debug');
    } finally {
      delete window.__APP_CONFIG__;
    }
  });

  it('parses string values and trims trailing slashes from the API URL', () => {
    const config = readAppConfig({
      API_BASE_URL: 'https://api.example.com/',
      LOG_LEVEL: 'warn',
      LOG_FORMAT: 'json',
      ENABLE_MOCKS: 'true',
    });

    expect(config).toEqual({
      apiBaseUrl: 'https://api.example.com',
      logLevel: 'warn',
      logFormat: 'json',
      enableMocks: true,
    });
  });

  it.each(['http://localhost:8000', 'https://[::1]:8443/', 'https://api.example.com'])(
    'accepts the API origin %s',
    (url) => {
      expect(readAppConfig({ API_BASE_URL: url }).apiBaseUrl).toBe(url.replace(/\/$/, ''));
    },
  );

  it.each([
    'api.example.com',
    'ftp://x',
    'https://x/api',
    'https://x?a',
    'https://x; script-src *',
    'https://x:99999',
  ])('rejects the API base URL %s', (url) => {
    expect(() => readAppConfig({ API_BASE_URL: url })).toThrow(/API_BASE_URL/);
  });

  it('rejects invalid values with a readable message', () => {
    expect(() => readAppConfig({ LOG_LEVEL: 'verbose' })).toThrow(InvalidConfigError);
    expect(() => readAppConfig({ LOG_LEVEL: 'verbose' })).toThrow(/LOG_LEVEL/);
  });
});
