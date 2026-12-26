import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';

import { expect, test } from './fixtures';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

const FOLLOWED = 'All releases by the artists I follow';
const LABEL = 'All releases on the label Night Harbour Records';
const ARTIST = 'All releases by artist Paper Lanterns';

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

const openQueue = async (page: Page) => {
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: /Queue/ }).click();
  await expect(page.getByRole('heading', { name: 'Queue', level: 1 })).toBeVisible();
};

const queued = (page: Page) =>
  page.getByRole('region', { name: 'Unfinished' }).locator('li[draggable="true"]');

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
});

test('a job is written, previewed, corrected and started', async ({ page }) => {
  const form = page.getByRole('region', { name: 'New job' });
  await form.getByRole('textbox', { name: 'Artist name or link' }).fill('Glass Orchard');
  await form.getByRole('textbox', { name: 'Artist name or link' }).press('Enter');
  const spotify = form.getByRole('listitem', { name: 'Spotify' });
  await expect(spotify).toContainText('184,200 followers');
  await expect(spotify).toContainText('Requests: about 42');
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);

  await form.getByRole('button', { name: 'Change the match on Spotify' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expectAccessible(page);
  await page.getByRole('button', { name: 'Choose Glass Orchard' }).click();
  await expect(spotify).toContainText('37 followers');

  await form.getByRole('button', { name: 'Start job' }).click();

  await expect(page.getByRole('button', { name: 'Open the job' })).toBeVisible();
  await openQueue(page);
  await expect(queued(page).last()).toHaveAttribute(
    'aria-label',
    'All releases by artist Glass Orchard',
  );
});

test('the queue is reordered, paused and cancelled', async ({ page }) => {
  await openQueue(page);
  await expect(queued(page)).toHaveCount(3);
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);

  await page.getByRole('button', { name: `Move up: ${ARTIST}` }).press('Enter');
  await expect(queued(page).nth(1)).toHaveAttribute('aria-label', ARTIST);
  await expect(page.getByRole('button', { name: `Move up: ${ARTIST}` })).toBeFocused();

  await queued(page)
    .filter({ hasText: FOLLOWED })
    .dragTo(queued(page).filter({ hasText: LABEL }));
  await expect(queued(page).first()).toHaveAttribute('aria-label', FOLLOWED);

  await page.getByRole('button', { name: `Pause: ${ARTIST}` }).click();
  await expect(queued(page).filter({ hasText: ARTIST })).toContainText('Paused');
  await page.getByRole('button', { name: `Continue: ${ARTIST}` }).click();
  await expect(queued(page).filter({ hasText: ARTIST })).toContainText('Queued');

  await page.getByRole('button', { name: `Cancel: ${ARTIST}` }).click();
  await expectAccessible(page);
  await page.getByRole('button', { name: 'Cancel the job' }).click();
  await expect(queued(page)).toHaveCount(2);
});

test('a job that waits for a quota says until when', async ({ page }) => {
  await openQueue(page);

  await queued(page).filter({ hasText: FOLLOWED }).getByRole('link', { name: FOLLOWED }).click();

  await expect(page.getByRole('heading', { name: FOLLOWED })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Spotify' })).toContainText(
    'Waiting for quota, continues',
  );
  await expect(page.getByRole('region', { name: 'Log' })).toContainText('waits until');
  await expectAccessible(page);
  await expectNoSidewaysScroll(page);
});

test('a failed job says why and runs again', async ({ page }) => {
  await page
    .getByRole('region', { name: 'Needs attention' })
    .getByRole('link', { name: /Open the job: A job failed/ })
    .click();

  await expect(page.getByRole('region', { name: 'Discogs' })).toContainText(
    'Discogs has nothing at this address.',
  );
  await expectAccessible(page);
  await page.getByRole('button', { name: /^Run again:/ }).click();
  await expect(page.getByRole('button', { name: /^Cancel:/ })).toBeVisible();
});

for (const scheme of ['light', 'dark'] as const) {
  test(`the queue and a job are accessible in the ${scheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await openQueue(page);
    await expect(queued(page)).toHaveCount(3);
    await expectAccessible(page);
    await queued(page).filter({ hasText: LABEL }).getByRole('link', { name: LABEL }).click();
    await expect(page.getByRole('region', { name: 'Discogs' })).toBeVisible();
    await expectAccessible(page);
  });
}
