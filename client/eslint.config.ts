import js from '@eslint/js';
import eslintComments from '@eslint-community/eslint-plugin-eslint-comments/configs';
import vitest from '@vitest/eslint-plugin';
import { defineConfig, globalIgnores } from 'eslint/config';
import prettier from 'eslint-config-prettier/flat';
import { createTypeScriptImportResolver } from 'eslint-import-resolver-typescript';
import boundaries from 'eslint-plugin-boundaries';
import checkFile from 'eslint-plugin-check-file';
import importX from 'eslint-plugin-import-x';
import jsxA11y from 'eslint-plugin-jsx-a11y';
import reactDom from 'eslint-plugin-react-dom';
import reactHooks from 'eslint-plugin-react-hooks';
import { reactRefresh } from 'eslint-plugin-react-refresh';
import reactX from 'eslint-plugin-react-x';
import testingLibrary from 'eslint-plugin-testing-library';
import globals from 'globals';
import tseslint from 'typescript-eslint';

// Feature-Sliced Design layers, from top to bottom. A layer may import only the layers below it.
const LAYERS = ['app', 'pages', 'widgets', 'features', 'entities', 'shared'] as const;
const below = (layer: (typeof LAYERS)[number]) => LAYERS.slice(LAYERS.indexOf(layer) + 1);
// Micromatch pattern matching any of `names`; braces need at least two alternatives.
const anyOf = (names: readonly string[]) =>
  names.length === 1 ? names[0] : `{${names.join(',')}}`;

// Vitest tests and their helpers; Playwright tests live in `tests/e2e`.
const TEST_FILES = ['tests/{unit,scripts,support}/**/*.{ts,tsx}'];

/** Disallows `source` outside the listed element types. */
const onlyIn = (source: string, types: readonly string[], message: string) => [
  {
    from: { element: { type: `!${anyOf(types)}` } },
    disallow: { to: { module: { source } } },
    message,
  },
];

export default defineConfig(
  globalIgnores([
    'dist/',
    'coverage/',
    'playwright-report/',
    'test-results/',
    'src/shared/api/generated/',
    '**/*.d.css.ts',
  ]),

  js.configs.recommended,
  tseslint.configs.strictTypeChecked,
  tseslint.configs.stylisticTypeChecked,
  eslintComments.recommended,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
    linterOptions: { reportUnusedDisableDirectives: 'error' },
    rules: {
      // Every suppression must explain itself: `// eslint-disable-next-line rule -- reason`.
      '@eslint-community/eslint-comments/require-description': 'error',
      '@eslint-community/eslint-comments/no-unlimited-disable': 'error',
      '@typescript-eslint/consistent-type-imports': [
        'error',
        { fixStyle: 'separate-type-imports' },
      ],
      '@typescript-eslint/restrict-template-expressions': ['error', { allowNumber: false }],
      '@typescript-eslint/switch-exhaustiveness-check': 'error',
      complexity: ['error', 8],
      eqeqeq: ['error', 'always'],
      'no-console': 'error',
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              regex: '^\\.\\./\\.\\./',
              message: 'Import from another slice through its public API: `@/<layer>/<slice>`.',
            },
            {
              regex:
                '^@/(?!shared/lib/|pages/(collection|jobs)/|entities/[^/]+/@x/[^/]+$)[^/]+/[^/]+/.+|^@/shared/lib/[^/]+/.+|^@/pages/(collection|jobs)/[^/]+/.+',
              message:
                'Import a slice or shared segment through its public API (`@/<layer>/<slice>`, `@/shared/lib/<name>`, entity `@x/<consumer>`), not its internals.',
            },
          ],
        },
      ],
    },
  },

  // Imports: order, cycles, and undeclared packages.
  {
    plugins: { 'import-x': importX },
    settings: {
      'import-x/resolver-next': [createTypeScriptImportResolver({ alwaysTryTypes: true })],
      // The resolver reads the root tsconfig, which does not map the test-only `@tests` alias.
      'import-x/internal-regex': '^@tests/',
    },
    rules: {
      // Type-only imports are whole `import type` statements, which `verbatimModuleSyntax` erases.
      'import-x/consistent-type-specifier-style': ['error', 'prefer-top-level'],
      'import-x/first': 'error',
      'import-x/newline-after-import': 'error',
      'import-x/no-default-export': 'error',
      'import-x/no-cycle': 'error',
      'import-x/no-duplicates': 'error',
      'import-x/no-self-import': 'error',
      'import-x/no-useless-path-segments': 'error',
      // Only declared dependencies may be imported; transitive packages are not part of the API.
      'import-x/no-extraneous-dependencies': [
        'error',
        {
          devDependencies: [
            ...TEST_FILES,
            'src/shared/mocks/**',
            'src/shared/mock-worker/**',
            // Loaded only in development builds.
            'src/app/layouts/devtools.tsx',
            '*.config.{ts,mjs}',
            'scripts/**',
            'tests/e2e/**',
          ],
        },
      ],
      'import-x/order': [
        'error',
        {
          groups: ['builtin', 'external', 'internal', 'parent', ['sibling', 'index']],
          pathGroups: [
            { pattern: '@/**', group: 'internal' },
            // CSS modules close the import list, after the code they style.
            {
              pattern: '{.,..}/**/*.module.css',
              patternOptions: { dot: true },
              group: 'index',
              position: 'after',
            },
          ],
          'newlines-between': 'always',
          alphabetize: { order: 'asc', caseInsensitive: true },
          // Names inside `{ … }` of imports and re-exports, alphabetically regardless of `type`.
          named: { enabled: true, types: 'mixed' },
        },
      ],
    },
  },

  // React: hooks and React Compiler rules, DOM pitfalls, accessibility.
  {
    files: ['src/**/*.{ts,tsx}', 'tests/{unit,support}/**/*.{ts,tsx}'],
    extends: [
      reactX.configs['recommended-type-checked'],
      reactDom.configs.recommended,
      reactHooks.configs.flat['recommended-latest'],
      jsxA11y.flatConfigs.strict,
    ],
    languageOptions: { globals: globals.browser },
  },

  // File and folder names: kebab-case, extensions such as `.test` and `.module` aside; `@x` is FSD's.
  {
    files: ['{src,tests,scripts}/**/*.{ts,tsx}'],
    plugins: { 'check-file': checkFile },
    rules: {
      'check-file/filename-naming-convention': [
        'error',
        { '**/*.{ts,tsx}': 'KEBAB_CASE' },
        { ignoreMiddleExtensions: true },
      ],
      'check-file/folder-naming-convention': [
        'error',
        { '{src,tests,scripts}/**/': 'KEBAB_CASE' },
        { ignoreWords: ['@x'] },
      ],
    },
  },
  // CSS modules: only their names are linted, through the plugin's empty-file processor.
  {
    files: ['src/**/*.css'],
    ignores: ['**/*.css/**'],
    plugins: { 'check-file': checkFile },
    processor: 'check-file/eslint-processor-check-file',
  },
  // The processor's virtual block is `<file>.css/0_<absolute path>`, so the pattern ends in `.css`.
  {
    files: ['src/**/*.css/**/*.css'],
    extends: [tseslint.configs.disableTypeChecked],
    plugins: { 'check-file': checkFile },
    rules: {
      'check-file/filename-naming-convention': [
        'error',
        { '**/*.css': 'KEBAB_CASE' },
        { ignoreMiddleExtensions: true },
      ],
    },
  },

  // Fast Refresh: a module that exports anything but components reloads the page instead.
  { files: ['src/**/*.tsx'], extends: [reactRefresh.configs.vite()] },

  // Architecture: Feature-Sliced Design layers, public APIs, and package placement.
  {
    files: ['src/**/*.{ts,tsx}'],
    plugins: { boundaries },
    settings: {
      'import/resolver': { typescript: { alwaysTryTypes: true } },
      'boundaries/include': ['src/**/*'],
      'boundaries/elements': [
        { type: 'app', pattern: 'src/app', partialMatch: false },
        // Each `shared/lib/<name>` is a separate segment with its own public API.
        { type: 'shared', pattern: 'src/shared/lib/*', capture: ['slice'], partialMatch: false },
        // Pages of one subject are grouped in a folder, which keeps the layer readable.
        {
          type: 'pages',
          pattern: 'src/pages/(collection|jobs)/*',
          capture: ['group', 'slice'],
          partialMatch: false,
        },
        ...LAYERS.filter((layer) => layer !== 'app').map((layer) => ({
          type: layer,
          pattern: `src/${layer}/*`,
          capture: ['slice'],
          partialMatch: false,
        })),
      ],
    },
    rules: {
      'boundaries/no-unknown-files': 'error',
      'boundaries/dependencies': [
        'error',
        {
          default: 'disallow',
          // Check package imports too; imports within one slice are never checked.
          checkAllOrigins: true,
          message:
            '{{from.element.type}} must not import {{to.element.type}}{{to.module.source}} here; see docs/architecture.md',
          policies: [
            // Lower layers, only through their public API.
            ...LAYERS.map((layer) => ({
              from: { element: { type: layer } },
              allow: {
                to: {
                  element: {
                    type: anyOf(below(layer)),
                    fileInternalPath: 'index.{ts,tsx}',
                  },
                },
              },
            })),
            // Entities reach each other only through the `@x/<consumer>` API made for the consumer.
            {
              from: { element: { type: 'entities' } },
              allow: {
                to: {
                  element: {
                    type: 'entities',
                    fileInternalPath: '@x/{{from.element.captured.slice}}.ts',
                  },
                },
              },
            },
            // Shared segments may use each other.
            {
              from: { element: { type: 'shared' } },
              allow: { to: { element: { type: 'shared', fileInternalPath: 'index.{ts,tsx}' } } },
            },
            // Packages: any, except those limited to specific places below.
            { allow: { to: { module: { origin: '{external,core}' } } } },
            ...onlyIn(
              '@tanstack/react-router',
              ['app', 'pages'],
              'Routing belongs to app and pages; pass data and callbacks down as props.',
            ),
            ...onlyIn(
              '@tanstack/react-router-devtools',
              ['app'],
              'Devtools are mounted in app only.',
            ),
            ...onlyIn(
              '@tanstack/react-query-devtools',
              ['app'],
              'Devtools are mounted in app only.',
            ),
            {
              from: { element: { type: '!shared', captured: { slice: '!{mocks,mock-worker}' } } },
              disallow: { to: { module: { source: 'msw' } } },
              message: 'MSW handlers live in shared/mocks.',
            },
            {
              from: { element: { type: 'shared', captured: { slice: '!{mocks,mock-worker}' } } },
              disallow: { to: { module: { source: 'msw' } } },
              message: 'MSW handlers live in shared/mocks.',
            },
            {
              from: { element: { type: '!shared', captured: { slice: '!{api}' } } },
              disallow: { to: { module: { source: '@hey-api/*' } } },
              message: 'Use the generated SDK through @/shared/api.',
            },
          ],
        },
      ],
    },
  },

  // Tests.
  {
    files: TEST_FILES,
    extends: [vitest.configs.recommended],
    rules: {
      '@typescript-eslint/no-non-null-assertion': 'off',
      'vitest/consistent-test-it': ['error', { fn: 'it' }],
      'vitest/no-focused-tests': 'error',
      'vitest/no-disabled-tests': 'error',
      'vitest/require-top-level-describe': 'off',
      // Tests stub the console and pass methods to `expect()`; asymmetric matchers are typed `any`.
      'no-console': 'off',
      '@typescript-eslint/unbound-method': 'off',
      '@typescript-eslint/no-unsafe-assignment': 'off',
      '@typescript-eslint/no-unsafe-argument': 'off',
    },
  },

  // Tests sit outside the slices: unit tests exercise slice internals.
  { files: ['tests/**/*.{ts,tsx}'], rules: { 'no-restricted-imports': 'off' } },

  { files: ['tests/unit/**/*.test.{ts,tsx}'], extends: [testingLibrary.configs['flat/react']] },

  // Vitest runs without globals, so Testing Library cannot register its automatic cleanup.
  { files: ['tests/support/setup.ts'], rules: { 'testing-library/no-manual-cleanup': 'off' } },
  // `logger.debug()` is the code under test, not a Testing Library debug call.
  {
    files: ['tests/unit/shared/lib/logger/*.test.ts'],
    rules: { 'testing-library/no-debugging-utils': 'off' },
  },

  // Tools load these files through their default export.
  {
    files: ['*.config.{ts,mjs}', 'types/**/*.d.ts', 'src/app/layouts/devtools.tsx'],
    rules: { 'import-x/no-default-export': 'off' },
  },

  // The logger is the only place that writes to the console.
  { files: ['src/shared/lib/logger/logger.ts'], rules: { 'no-console': 'off' } },

  // Node scripts and configuration.
  {
    files: ['*.config.ts', 'scripts/**/*.ts', 'tests/{e2e,scripts}/**/*.ts'],
    languageOptions: { globals: globals.node },
  },
  {
    files: ['scripts/**/*.ts'],
    rules: { 'no-console': 'off' },
  },

  // Plain JavaScript configs are outside the TypeScript projects.
  { files: ['**/*.mjs'], extends: [tseslint.configs.disableTypeChecked] },

  prettier,
);
