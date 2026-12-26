import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

const read = (file: string): string =>
  readFileSync(resolve(import.meta.dirname, '../..', file), 'utf8');

const miseTool = (name: string): string | undefined =>
  new RegExp(`^${name} = "([^"]+)"`, 'm').exec(read('mise.toml'))?.[1];

const packageJson = JSON.parse(read('package.json')) as {
  packageManager: string;
  engines: { node: string };
};

// Dependabot updates package.json and the Dockerfile but not mise.toml.
describe('pinned tool versions', () => {
  it('uses the mise.toml Node version as the engines lower bound', () => {
    expect(packageJson.engines.node).toBe(`>=${String(miseTool('node'))}`);
  });

  it('uses the mise.toml pnpm version as the package manager', () => {
    expect(packageJson.packageManager).toBe(`pnpm@${String(miseTool('pnpm'))}`);
  });

  it('builds the image on the mise.toml Node major version', () => {
    const imageMajor = /^ARG NODE_IMAGE=node:(\d+)-/m.exec(read('Dockerfile'))?.[1];

    expect(imageMajor).toBe(miseTool('node')?.split('.')[0]);
  });
});
