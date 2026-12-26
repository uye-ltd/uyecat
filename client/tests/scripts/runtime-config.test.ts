import { describe, expect, it, vi } from 'vitest';

import { renderRuntimeConfig, runtimeConfigPlugin } from '../../scripts/runtime-config';

describe('renderRuntimeConfig', () => {
  it('exposes schema settings without the prefix, sorted', () => {
    expect(
      renderRuntimeConfig({
        APP_LOG_LEVEL: 'debug',
        HOME: '/root',
        APP_API_BASE_URL: 'https://x',
        APP_LOG_FORMAT: undefined,
      }),
    ).toBe('window.__APP_CONFIG__ = {"API_BASE_URL":"https://x","LOG_LEVEL":"debug"};\n');
  });

  it('does not expose APP_* variables missing from the schema', () => {
    expect(renderRuntimeConfig({ APP_TOKEN: 'secret', APP_LOG_LEVEL: 'info' })).toBe(
      'window.__APP_CONFIG__ = {"LOG_LEVEL":"info"};\n',
    );
  });

  it('escapes characters that could close the script element', () => {
    expect(renderRuntimeConfig({ APP_LOG_LEVEL: '</script>' })).toContain('"\\u003c/script>"');
  });
});

describe('runtimeConfigPlugin', () => {
  it('serves config.js from the environment with mocks off by default', () => {
    const plugin = runtimeConfigPlugin();
    const use = vi.fn();
    const res = { setHeader: vi.fn(), end: vi.fn() };
    (plugin.configResolved as (config: object) => void)({ mode: 'test', envDir: '/nonexistent' });
    (plugin.configureServer as (server: object) => void)({ middlewares: { use } });
    (plugin.configurePreviewServer as (server: object) => void)({ middlewares: { use } });

    const handler = use.mock.calls[0]?.[1] as (req: unknown, res: unknown) => void;
    handler({}, res);

    expect(use).toHaveBeenCalledTimes(2);
    expect(res.setHeader).toHaveBeenCalledWith('Cache-Control', 'no-store');
    expect(res.end).not.toHaveBeenCalledWith(expect.stringContaining('ENABLE_MOCKS'));
  });
});
