import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';

import { expect, test } from './fixtures';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

async function expectAccessible(page: Page): Promise<void> {
  const builder = new AxeBuilder({ page })
    .withTags(WCAG)
    // Base UI traps focus with hidden focusable spans.
    .exclude('[data-base-ui-focus-guard]');
  expect((await builder.analyze()).violations).toEqual([]);
}

async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
}

const section = async (page: Page, name: RegExp) => {
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name }).click();
};

const rows = (page: Page, name = 'Artists') =>
  page.getByRole('region', { name, exact: true }).locator('tbody tr');

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
});

test('the list is filtered, paged, left and come back to', async ({ page }) => {
  await section(page, /^Artists/);
  await expect(rows(page)).toHaveCount(50);
  // On a phone the sections are two rows of four keys.
  const keys = page.getByRole('navigation', { name: 'Main' }).getByRole('link');
  const size = page.viewportSize();
  if (size !== null && size.width < 500) {
    await page.setViewportSize({ width: 390, height: size.height });
    const boxes = await keys.evaluateAll((found) =>
      found.map((key) => key.getBoundingClientRect().toJSON() as DOMRect),
    );
    expect(boxes).toHaveLength(8);
    expect(new Set(boxes.map(({ top }) => Math.round(top))).size).toBe(2);
    expect(Math.min(...boxes.map(({ left }) => left))).toBeGreaterThanOrEqual(0);
    expect(Math.max(...boxes.map(({ right }) => right))).toBeLessThanOrEqual(390);
  }
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);

  await page.getByRole('button', { name: 'Load more' }).press('Enter');
  await expect(rows(page)).toHaveCount(63);

  const far = page.getByRole('link', { name: 'Test Ensemble 55' });
  await far.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => window.scrollY);
  await far.click();
  await expect(page.getByRole('heading', { name: 'Test Ensemble 55', level: 1 })).toBeVisible();

  await page.goBack();
  await expect(rows(page)).toHaveCount(63);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(before / 2);

  await page.getByRole('combobox', { name: 'Source' }).click();
  await page.getByRole('option', { name: 'Bandcamp' }).click();
  await expect(rows(page)).toHaveCount(2);
  await expect(page).toHaveURL(/source=bandcamp/);
  await page.reload();
  await expect(rows(page)).toHaveCount(2);
});

test('an artist page leads to a job that is previewed, not started', async ({ page }) => {
  await section(page, /^Artists/);
  await page.getByRole('link', { name: 'Glass Orchard', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Glass Orchard', level: 1 })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Releases of their own' })).toContainText(
    'Low Tide',
  );
  await expect(page.getByRole('region', { name: 'Completeness', exact: true })).toContainText(
    '8 of 12 releases listed',
  );
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);

  await page.getByRole('link', { name: 'Load the rest from Spotify' }).click();
  await expect(page.getByRole('heading', { name: 'New job', level: 1 })).toBeAttached();
  await expect(page.getByRole('listitem', { name: 'Spotify' })).toContainText('Requests');
  await expect(page.getByRole('button', { name: 'Start job' })).toBeVisible();
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);
});

test('a label is opened from its list', async ({ page }) => {
  await section(page, /^Labels/);
  await expect(rows(page, 'Labels')).toHaveCount(2);
  await expectAccessible(page);
  await page.getByRole('link', { name: 'Night Harbour Records' }).click();
  await expect(page.getByRole('region', { name: 'Releases on the label' })).toContainText(
    'Low Tide',
  );
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);
});

test('search finds artists and labels and leads to them', async ({ page }) => {
  await section(page, /^Search/);
  const field = page.getByRole('searchbox', { name: 'Search the catalog' });
  await expect(field).toBeFocused();
  await field.fill('night');
  await expect(page.getByRole('region', { name: 'Artists' })).toContainText('Night Choir');
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);
  await page.getByRole('link', { name: /Night Choir/ }).click();
  await expect(page.getByRole('heading', { name: 'Night Choir', level: 1 })).toBeVisible();
  await page.goBack();
  await expect(field).toHaveValue('night');
});

test.describe('an old address', () => {
  // The refusal is what is tested: the browser and the query cache both report it.
  test.use({ allowedBrowserErrors: [/status of 404|Query failed.*not in the catalog/s] });

  test('that leads nowhere offers search', async ({ page }) => {
    await page.goto('/artists/999');
    await expect(page.getByRole('heading', { name: 'No such artist' })).toBeVisible();
    await expectAccessible(page);
  });
});
