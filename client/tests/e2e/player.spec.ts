import AxeBuilder from '@axe-core/playwright';

import { expect, test } from './fixtures';
import { section } from './sections';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const SDK = 'script[src="https://sdk.scdn.co/spotify-player.js"]';

// The mock worker serves a stand-in for the SDK and answers the player API; the CSP is the real one.
for (const scheme of ['light', 'dark'] as const) {
  test(`plays with a bar that stays, fits and is accessible in the ${scheme} theme`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto('/library?view=playlists');
    const first = page.getByRole('button', { name: /^Play / }).first();
    await expect(first).toBeVisible();
    await expect(page.locator(SDK)).toHaveCount(0);

    await first.click();

    const player = page.getByRole('complementary', { name: 'Player' });
    await expect(player.getByRole('button', { name: 'Pause' })).toBeVisible();
    await expect(player.getByRole('link', { name: 'Demo track 1' })).toBeVisible();
    await expect(page.locator(SDK)).toHaveCount(1);
    await section(page, /^Search/);
    await expect(player.getByRole('link', { name: 'Demo track 1' })).toBeVisible();

    const { violations } = await new AxeBuilder({ page }).withTags(WCAG).analyze();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(violations).toEqual([]);
    expect(overflow).toBe(0);

    await player.getByRole('button', { name: 'Pause' }).click();
    await expect(player.getByRole('button', { name: 'Play', exact: true })).toBeVisible();
  });
}

test('says in the bar why it cannot play', async ({ page }) => {
  await page.goto('/library?view=playlists');
  await page
    .getByRole('button', { name: /^Play / })
    .first()
    .click();
  const player = page.getByRole('complementary', { name: 'Player' });
  await expect(player.getByRole('link', { name: 'Demo track 1' })).toBeVisible();

  await page.evaluate(() => {
    // The stand-in for the SDK hangs itself on the window.
    const { fakeSpotify } = window as unknown as {
      fakeSpotify?: { emit: (event: string, value: unknown) => void };
    };
    fakeSpotify?.emit('account_error', {});
  });

  await expect(player.getByRole('alert')).toContainText('Spotify Premium is required.');
  await expect(player.getByRole('link', { name: 'Open in Spotify' })).toBeVisible();
});
