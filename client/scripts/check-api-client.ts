import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { diffDirectories, generateApiClient, GENERATED_DIR } from './api-client.ts';

const outputDir = mkdtempSync(join(tmpdir(), 'api-client-'));
try {
  await generateApiClient(outputDir);
  // Expected: freshly generated; actual: committed.
  const differences = diffDirectories(outputDir, GENERATED_DIR);
  if (differences.length > 0) {
    console.error(
      `The API client is out of date with openapi/openapi.json. Run \`pnpm api:generate\`.\n${differences.join('\n')}`,
    );
    process.exitCode = 1;
  } else {
    console.log('The API client is up to date.');
  }
} finally {
  rmSync(outputDir, { recursive: true, force: true });
}
