import AxeBuilder from '@axe-core/playwright';

import { expect, test } from './fixtures';
import { section } from './sections';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

const PAGES = [
  { name: /^Settings/, ready: 'Scans' },
  { name: /^Statistics/, ready: 'Database' },
] as const;

for (const scheme of ['light', 'dark'] as const) {
  for (const { name, ready } of PAGES) {
    test(`${ready} is accessible in the ${scheme} theme and fits`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto('/');
      await section(page, name);
      await expect(page.getByRole('region', { name: ready })).toBeVisible();
      await expect(page.getByRole('status', { name: /^Loading/ })).toHaveCount(0);

      const { violations } = await new AxeBuilder({ page }).withTags(WCAG).analyze();
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );

      expect(violations).toEqual([]);
      expect(overflow).toBe(0);
    });
  }
}

test('the code of a Spotify login leaves the address at once', async ({ page }) => {
  await page.goto('/spotify/callback?code=secret&state=s');

  await expect(page.getByText('You are logged in to Spotify.')).toBeVisible();
  expect(page.url()).toMatch(/\/spotify\/callback$/);
});

test('logging out of Spotify asks first', async ({ page }) => {
  await page.goto('/settings');
  const account = page.getByRole('region', { name: 'Spotify account' });
  await account.getByRole('button', { name: 'Log out' }).click();

  await page.getByRole('alertdialog').getByRole('button', { name: 'Log out' }).click();

  await expect(account.getByText('Not logged in')).toBeVisible();
});
