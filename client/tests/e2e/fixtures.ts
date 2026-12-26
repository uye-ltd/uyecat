import { expect, test as base } from '@playwright/test';

/** Playwright `test` that fails on browser console errors and uncaught exceptions (CSP violations included). */
export const test = base.extend<{
  /** Browser errors a test expects; any other error fails it. */
  allowedBrowserErrors: readonly RegExp[];
  failOnBrowserErrors: undefined;
}>({
  allowedBrowserErrors: [[], { option: true }],
  failOnBrowserErrors: [
    async ({ page, allowedBrowserErrors }, use) => {
      const errors: string[] = [];
      const record = (text: string): void => {
        if (!allowedBrowserErrors.some((pattern) => pattern.test(text))) {
          errors.push(text);
        }
      };
      page.on('console', (message) => {
        if (message.type() === 'error') {
          record(message.text());
        }
      });
      page.on('pageerror', (error) => {
        record(error.message);
      });
      await use(undefined);
      expect(errors).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
