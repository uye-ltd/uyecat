import fsd from '@feature-sliced/steiger-plugin';
import { defineConfig } from 'steiger';

export default defineConfig([
  ...fsd.configs.recommended,
  {
    // Generated code is not part of the slice structure.
    ignores: ['**/generated/**', '**/*.d.css.ts'],
  },
  {
    // Most widgets and features serve one screen, which the rule would report.
    rules: { 'fsd/insignificant-slice': 'off' },
  },
]);
