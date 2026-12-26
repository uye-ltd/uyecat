import AxeBuilder from '@axe-core/playwright';

import { expect, test } from './fixtures';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

for (const scheme of ['light', 'dark'] as const) {
  test(`the dashboard is accessible in the ${scheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto('/');
    await expect(page.getByRole('table', { name: 'State of the sources' })).toBeVisible();

    const { violations } = await new AxeBuilder({ page }).withTags(WCAG).analyze();

    expect(violations).toEqual([]);
  });
}

test('the page does not scroll sideways', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('region', { name: 'Collection' })).toBeVisible();

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );

  expect(overflow).toBe(0);
});

test('the theme key overrides the system and is remembered', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('/');
  const background = () =>
    page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);
  await page.getByRole('button', { name: 'Dark theme' }).click();
  await expect.poll(background).toBe('rgb(16, 20, 28)');

  await page.reload();

  await expect(page.getByRole('button', { name: 'Light theme' })).toBeVisible();
  await expect.poll(background).toBe('rgb(16, 20, 28)');
});

test('the keyboard reaches the content first', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();

  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');

  await expect(page.locator('main')).toBeFocused();
});

test.describe('without a session', () => {
  // The browser reports the refused request itself.
  test.use({ allowedBrowserErrors: [/status of 401/] });

  test('signing out asks to sign in again', async ({ page }) => {
    await page.goto('/');

    await page.getByRole('button', { name: 'Sign out' }).click();

    await expect(page.getByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/auth/login?next=%2F',
    );
  });
});
