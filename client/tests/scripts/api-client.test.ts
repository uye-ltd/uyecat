// @vitest-environment node
// happy-dom's fetch cannot read the local OpenAPI file that the generator loads.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

import { afterEach, describe, expect, it } from 'vitest';

import { diffDirectories, generateApiClient, GENERATED_DIR } from '../../scripts/api-client';

const directories: string[] = [];

afterEach(() => {
  for (const directory of directories.splice(0)) {
    rmSync(directory, { recursive: true, force: true });
  }
});

function createDirectory(files: Record<string, string>): string {
  const directory = mkdtempSync(join(tmpdir(), 'api-client-test-'));
  directories.push(directory);
  for (const [file, content] of Object.entries(files)) {
    mkdirSync(dirname(join(directory, file)), { recursive: true });
    writeFileSync(join(directory, file), content);
  }
  return directory;
}

describe('diffDirectories', () => {
  it('reports nothing for identical directories', () => {
    const files = { 'a.ts': 'a', 'core/b.ts': 'b' };

    expect(diffDirectories(createDirectory(files), createDirectory(files))).toEqual([]);
  });

  it('reports missing, extra, and changed files', () => {
    const expected = createDirectory({ 'a.ts': 'a', 'core/b.ts': 'b', 'c.ts': 'c' });
    const actual = createDirectory({ 'a.ts': 'a', 'core/b.ts': 'changed', 'd.ts': 'd' });

    expect(diffDirectories(expected, actual)).toEqual([
      'changed: core/b.ts',
      'extra: d.ts',
      'missing: c.ts',
    ]);
  });
});

describe('generateApiClient', () => {
  it('reproduces the committed client', async () => {
    const outputDir = createDirectory({});

    await generateApiClient(outputDir);

    expect(diffDirectories(outputDir, GENERATED_DIR)).toEqual([]);
  });
});
