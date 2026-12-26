import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';

import { expect, test } from './fixtures';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

/** No violations and nothing wider than the screen. */
async function expectSound(page: Page): Promise<void> {
  const builder = new AxeBuilder({ page })
    .withTags(WCAG)
    // Base UI traps focus with hidden focusable spans.
    .exclude('[data-base-ui-focus-guard]');
  expect((await builder.analyze()).violations).toEqual([]);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
}

const section = async (page: Page, name: RegExp) => {
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name }).click();
};

const rows = (page: Page, name: string) =>
  page.getByRole('region', { name, exact: true }).locator('tbody tr');

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
});

test('releases are filtered, paged, left and come back to', async ({ page }) => {
  await section(page, /^Releases/);
  await expect(rows(page, 'Releases')).toHaveCount(50);
  await expectSound(page);

  await page.getByRole('button', { name: 'Load more' }).press('Enter');
  await expect(rows(page, 'Releases')).toHaveCount(67);
  const far = page.getByRole('link', { name: 'Test Pressing 55' });
  await far.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => window.scrollY);
  await far.click();
  await expect(page.getByRole('heading', { name: 'Test Pressing 55', level: 1 })).toBeVisible();
  await page.goBack();
  await expect(rows(page, 'Releases')).toHaveCount(67);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(before / 2);

  await page.getByRole('combobox', { name: 'Type' }).click();
  await page.getByRole('option', { name: 'Compilations' }).click();
  await expect(page).toHaveURL(/type=compilation/);
  await expect(rows(page, 'Releases')).toHaveCount(2);
  await page.reload();
  await expect(rows(page, 'Releases')).toHaveCount(2);
});

test('a release shows its editions, unlinks a record and takes it back', async ({ page }) => {
  await section(page, /^Releases/);
  await page.getByRole('link', { name: 'Low Tide' }).click();
  await expect(page.getByRole('heading', { name: 'Low Tide', level: 1 })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Tracks of spotify:lowtide' })).toContainText(
    'Tidewater',
  );
  await expectSound(page);

  await page.getByRole('button', { name: 'Unlink discogs:501' }).click();
  const asked = page.getByRole('alertdialog', { name: 'Unlink this record?' });
  await expect(asked).toBeVisible();
  await expectSound(page);
  await asked.getByRole('button', { name: 'Unlink' }).click();
  await expect(page.getByText('Takes effect at the next catalog build.')).toBeVisible();
  await page.getByRole('button', { name: 'Undo unlinking discogs:501' }).click();
  await expect(page.getByRole('button', { name: 'Unlink discogs:501' })).toBeVisible();
});

test('the stored record is read, and copied', async ({ page, context, browserName }) => {
  if (browserName === 'chromium') {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  }
  await page.goto('/releases/101');
  await page.getByRole('button', { name: 'Raw JSON of discogs:501' }).click();
  const dialog = page.getByRole('dialog', { name: 'Stored record of Low Tide' });
  await expect(dialog).toContainText('"id": "discogs:501"');
  await expectSound(page);
  await dialog.getByRole('button', { name: 'Copy JSON of releases' }).click();
  await expect(page.getByText('JSON copied')).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('"Low Tide"');
});

test('tracks lead to their releases', async ({ page }) => {
  await section(page, /^Tracks/);
  await expect(rows(page, 'Tracks')).toHaveCount(50);
  await expectSound(page);
  await page.getByRole('link', { name: 'Tidewater' }).click();
  await expect(page.getByRole('heading', { name: 'Tidewater', level: 1 })).toBeVisible();
  await expectSound(page);
  await page.getByRole('link', { name: 'Low Tide' }).click();
  await expect(page.getByRole('heading', { name: 'Low Tide', level: 1 })).toBeVisible();
});

test('the library is browsed and leads to a job that is previewed', async ({ page }) => {
  await section(page, /^My library/);
  await expect(page.getByRole('region', { name: 'Followed artists' })).toContainText(
    'Glass Orchard',
  );
  await page.getByText('Removed since (1)').click();
  await expect(page.getByRole('region', { name: 'Artists no longer followed' })).toBeVisible();
  await expectSound(page);

  await page.getByRole('tab', { name: 'Albums' }).click();
  await expect(page.getByRole('region', { name: 'Saved albums' })).toContainText('Low Tide');
  await expectSound(page);
  await page.getByRole('tab', { name: 'Tracks' }).click();
  await expect(page.getByRole('region', { name: 'Saved tracks' })).toContainText('Salt Marsh');
  await expectSound(page);
  await page.getByRole('tab', { name: 'Playlists' }).click();
  await page.getByRole('link', { name: 'Morning Walk' }).click();
  await expect(page.getByRole('region', { name: 'Tracks of the playlist' })).toContainText(
    'Tidewater',
  );
  await expectSound(page);

  await page.getByRole('link', { name: 'Collect releases by its artists' }).click();
  await expect(page.getByRole('heading', { name: 'New job', level: 1 })).toBeAttached();
  await expect(page.getByRole('button', { name: 'Start job' })).toBeVisible();
});

test('the collection pages hold up in the dark theme', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  const pages = [
    ['/search?q=a', 'Artists'],
    ['/artists', 'Artists'],
    ['/artists/1', 'Completeness'],
    ['/labels', 'Labels'],
    ['/labels/1', 'Completeness'],
    ['/releases', 'Releases'],
    ['/releases/101', 'Editions'],
    ['/tracks', 'Tracks'],
    ['/tracks/1', 'Appears on'],
    ['/library', 'Followed artists'],
    ['/library?view=playlists', 'Playlists'],
    ['/library/playlists/morning', 'Tracks'],
  ] as const;
  for (const [path, region] of pages) {
    await page.goto(path);
    await expect(page.getByRole('region', { name: region, exact: true })).toBeVisible();
    await expectSound(page);
  }
});
