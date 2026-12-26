import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { afterEach, describe, expect, it } from 'vitest';

import { appConfigSchema } from '@/shared/config/schema';

import { renderRuntimeConfig } from '../../scripts/runtime-config';

const SCRIPT = 'nginx/entrypoint.d/16-runtime-config.envsh';

const directories: string[] = [];

afterEach(() => {
  for (const directory of directories.splice(0)) {
    rmSync(directory, { recursive: true, force: true });
  }
});

/** Sources the container entrypoint script like nginx does, in an environment holding only `env`. */
function runEntrypoint(env: Record<string, string>): {
  status: number | null;
  configJs: string | undefined;
  cspConnectSrc: string;
} {
  const directory = mkdtempSync(join(tmpdir(), 'runtime-config-'));
  directories.push(directory);
  const result = spawnSync('sh', ['-c', `. ${SCRIPT} && printf '%s' "$CSP_CONNECT_SRC"`], {
    encoding: 'utf8',
    env: {
      PATH: process.env['PATH'] ?? '',
      RUNTIME_CONFIG_DIR: directory,
      NGINX_ENVSUBST_OUTPUT_DIR: directory,
      ...env,
    },
  });
  let configJs: string | undefined;
  try {
    configJs = readFileSync(join(directory, 'config.js'), 'utf8');
  } catch {
    configJs = undefined;
  }
  return { status: result.status, configJs, cspConnectSrc: result.stdout };
}

describe('container runtime config entrypoint', () => {
  it('renders the same config.js as the dev server', () => {
    const env = {
      APP_LOG_LEVEL: 'debug',
      APP_API_BASE_URL: 'https://api.example.com/',
      APP_ENABLE_MOCKS: '',
      APP_LOG_FORMAT: 'multi\nAPP_FAKE=line\ttab\r\u0001\u001f"quote" \\back </script> ünïcode',
    };

    const { status, configJs } = runEntrypoint(env);

    expect(status).toBe(0);
    expect(configJs).toBe(renderRuntimeConfig(env));
  });

  it('publishes every schema setting and nothing else', () => {
    const settings = Object.fromEntries(
      Object.keys(appConfigSchema.shape).map((key) => [`APP_${key}`, '']),
    );

    const { status, configJs } = runEntrypoint({ ...settings, APP_TOKEN: 'secret' });

    expect(status).toBe(0);
    expect(configJs).toBe(renderRuntimeConfig(settings));
    for (const key of Object.keys(appConfigSchema.shape)) {
      expect(configJs).toContain(`"${key}":""`);
    }
    expect(configJs).not.toContain('TOKEN');
  });

  it('allows the API origin in connect-src', () => {
    expect(runEntrypoint({}).cspConnectSrc).toBe("'self'");
    expect(runEntrypoint({ APP_API_BASE_URL: 'https://api.example.com/' }).cspConnectSrc).toBe(
      "'self' https://api.example.com",
    );
  });

  it.each([
    ['', true],
    ['http://localhost:8000', true],
    ['https://api.example.com/', true],
    ['https://[::1]:8443', true],
    ['https://[::1]', true],
    ['http://localhost:080/', true],
    ['https://api.example.com:65535', true],
    ['https://api.example.com:65536', false],
    ['https://api.example.com:99999', false],
    ['https://api.example.com:0', false],
    ['https://api.example.com:', false],
    ['api.example.com', false],
    ['ftp://api.example.com', false],
    ['https://api.example.com/v1', false],
    ['https://api.example.com?x=1', false],
    ['https://api.example.com#x', false],
    ['https://api.example.com; script-src *', false],
    ['https://api.example.com\nhttps://evil.example', false],
  ])('validates APP_API_BASE_URL=%j like the browser schema', (url, valid) => {
    const { status } = runEntrypoint({ APP_API_BASE_URL: url });

    expect(status === 0).toBe(valid);
    expect(appConfigSchema.safeParse({ API_BASE_URL: url }).success).toBe(valid);
  });
});
