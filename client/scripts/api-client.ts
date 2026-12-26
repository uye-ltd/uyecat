import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

import { createClient } from '@hey-api/openapi-ts';
import { format, resolveConfig } from 'prettier';

import { apiClientConfig } from '../openapi-ts.config.ts';

/** Committed location of the generated API client. */
export const GENERATED_DIR = resolve(import.meta.dirname, '../src/shared/api/generated');

function listFiles(directory: string): string[] {
  return readdirSync(directory, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => relative(directory, join(entry.parentPath, entry.name)))
    .sort();
}

/** Generates the API client into `outputDir`, formatted as `pnpm api:generate` formats it. */
export async function generateApiClient(outputDir: string): Promise<void> {
  await createClient({
    ...apiClientConfig,
    input: resolve(import.meta.dirname, '..', apiClientConfig.input),
    output: { ...apiClientConfig.output, path: outputDir },
    logs: { file: false },
  });
  for (const file of listFiles(outputDir)) {
    const path = join(outputDir, file);
    // Resolve options for the committed path so the result matches the repository formatting.
    const options = await resolveConfig(join(GENERATED_DIR, file));
    writeFileSync(path, await format(readFileSync(path, 'utf8'), { ...options, filepath: path }));
  }
}

/** Lists files that are missing, extra, or different in `actualDir` compared with `expectedDir`. */
export function diffDirectories(expectedDir: string, actualDir: string): string[] {
  const expected = listFiles(expectedDir);
  const actual = new Set(listFiles(actualDir));
  const differences: string[] = [];
  for (const file of expected) {
    if (!actual.has(file)) {
      differences.push(`missing: ${file}`);
    } else if (
      readFileSync(join(expectedDir, file), 'utf8') !== readFileSync(join(actualDir, file), 'utf8')
    ) {
      differences.push(`changed: ${file}`);
    }
    actual.delete(file);
  }
  return [...differences, ...[...actual].map((file) => `extra: ${file}`)].sort();
}
