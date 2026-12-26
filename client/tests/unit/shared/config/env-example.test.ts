import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { appConfigSchema } from '@/shared/config/schema';

const envExample = readFileSync(resolve(process.cwd(), '.env.example'), 'utf8');

describe('.env.example', () => {
  it.each(Object.keys(appConfigSchema.shape))('documents APP_%s', (key) => {
    expect(envExample).toMatch(new RegExp(`^# APP_${key}=`, 'm'));
  });

  it.each(Object.entries(appConfigSchema.shape))('describes %s in the schema', (_key, field) => {
    expect(field.description).toBeTruthy();
  });
});
