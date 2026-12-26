/** @type {import('stylelint').Config} */
export default {
  extends: ['stylelint-config-standard', 'stylelint-config-css-modules'],
  plugins: ['stylelint-declaration-strict-value'],
  ignoreFiles: ['dist/**', 'coverage/**', 'docs/**'],
  rules: {
    // Overrides with !important hide a specificity problem; fix the selector instead.
    'declaration-no-important': true,
    // Form controls get their look from shared/ui components or their own class, never from
    // a parent's descendant selector such as `.page button`.
    'selector-disallowed-list': [
      ['/\\s(button|input|select|textarea)(?![\\w-])/'],
      { message: 'Style controls with a class or a shared/ui component, not `.parent button`' },
    ],
    // CSS module class names are used from TypeScript as `styles.camelCase`.
    'selector-class-pattern': [
      '^[a-z][a-zA-Z0-9]*$',
      { message: 'Use camelCase class names in CSS modules' },
    ],
    // Colors, spacing, radii, type, weights, and opacity levels come from design tokens in src/app/styles/tokens.css.
    'scale-unlimited/declaration-strict-value': [
      [
        '/color$/',
        'fill',
        'stroke',
        'background',
        'box-shadow',
        'z-index',
        'font-size',
        'font-family',
        'font-weight',
        'opacity',
        'border-radius',
        '/^(margin|padding|gap)/',
      ],
      {
        ignoreValues: {
          '': ['inherit', 'transparent', 'currentcolor', 'none', '0', 'auto', 'unset'],
          // Fully hidden and fully shown are states, not levels.
          opacity: ['0', '1'],
        },
        ignoreFunctions: false,
        disableFix: true,
      },
    ],
  },
  overrides: [
    {
      // Token definitions and global resets set raw values.
      files: ['src/app/styles/**/*.css'],
      rules: {
        'scale-unlimited/declaration-strict-value': null,
        'custom-property-empty-line-before': null,
        'declaration-no-important': null,
        'selector-disallowed-list': null,
      },
    },
  ],
};
