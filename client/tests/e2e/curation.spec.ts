import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';

import { expect, test } from './fixtures';
import { section } from './sections';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

/** No violations and nothing wider than the screen, in the theme shown and in the other one. */
async function expectSound(page: Page): Promise<void> {
  for (const colorScheme of ['dark', 'light'] as const) {
    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme });
    const builder = new AxeBuilder({ page })
      .withTags(WCAG)
      // Base UI traps focus with hidden focusable spans.
      .exclude('[data-base-ui-focus-guard]');
    expect((await builder.analyze()).violations).toEqual([]);
  }
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
}

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
});

test('pairs are decided with the keys, taken back and built', async ({ page }) => {
  await section(page, /^Matches/);
  await expect(page.getByRole('heading', { name: 'Matches', level: 1 })).toBeVisible();
  const second = page.getByRole('region', { name: 'Second record, Discogs' });
  await expect(second).toContainText('Norway');
  await expect(page.getByText('4 left to decide')).toBeVisible();
  await expectSound(page);

  await page.keyboard.press('s');
  await expect(page.getByText('3 left to decide')).toBeVisible();
  const decided = page.getByRole('region', { name: 'Decided' });
  await expect(decided).toContainText('waits for the next build');
  await page.keyboard.press('u');
  await expect(page.getByText('4 left to decide')).toBeVisible();
  await expect(decided).toContainText('No decisions yet');

  // The keys stay within reach of a thumb on a phone, above the sections.
  const same = page.getByRole('button', { name: /^Same/ });
  await expect(same).toBeInViewport();
  await same.click();
  await expect(page.getByText('3 left to decide')).toBeVisible();
  await expectSound(page);

  await page.getByRole('button', { name: 'Build now' }).click();
  await expect(page.getByText('A build is asked for and waits for a worker.')).toBeVisible();
});

test('an artist is marked, found by its mark, hidden and shown again', async ({ page }) => {
  await section(page, /^Artists/);
  await page.getByRole('link', { name: 'Glass Orchard', exact: true }).click();
  const marks = page.getByRole('region', { name: 'Your marks' });

  await marks.getByRole('button', { name: 'Favourite' }).click();
  await expect(marks.getByRole('button', { name: 'Favourite' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await marks.getByRole('combobox', { name: 'Add a tag' }).fill('dub');
  await marks.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(marks.getByRole('list', { name: 'Tags' })).toContainText('dub');
  await marks.getByRole('textbox', { name: 'Note' }).fill('Heard live.');
  await marks.getByRole('button', { name: 'Save note' }).click();
  await expect(marks).toContainText('Saved');
  await expectSound(page);

  await section(page, /^Tags and favourites/);
  await expectSound(page);
  await page.getByRole('link', { name: '1 artist tagged dub' }).click();
  const list = page.getByRole('region', { name: 'Artists' });
  await expect(list.locator('tbody tr')).toHaveCount(1);
  await expect(list).toContainText('Favourite');
  await expectSound(page);

  await page.getByRole('link', { name: 'Glass Orchard', exact: true }).click();
  await marks.getByRole('button', { name: 'Hide and don’t scan' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Hide' }).click();
  await expect(marks).toContainText('Hidden from lists and search');
  await expectSound(page);
  await marks.getByRole('button', { name: 'Show again' }).click();
  await expect(marks.getByRole('button', { name: 'Hide and don’t scan' })).toBeVisible();
});
