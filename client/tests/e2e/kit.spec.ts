import AxeBuilder from '@axe-core/playwright';

import { expect, test } from './fixtures';

const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

for (const scheme of ['light', 'dark'] as const) {
  test(`the components are accessible in the ${scheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    await page.goto('/_kit');
    await expect(page.getByRole('heading', { name: 'Components' })).toBeVisible();

    const { violations } = await new AxeBuilder({ page }).withTags(WCAG).analyze();

    expect(violations).toEqual([]);
  });
}

test('the lists and dialogs are accessible when open', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/_kit');
  const analyze = async () => {
    const builder = new AxeBuilder({ page })
      .withTags(WCAG)
      // Base UI traps focus with hidden focusable spans.
      .exclude('[data-base-ui-focus-guard]');
    return (await builder.analyze()).violations;
  };

  await page.getByRole('combobox', { name: /Sources/ }).click();
  await expect(page.getByRole('option', { name: 'Discogs' })).toBeVisible();
  expect(await analyze()).toEqual([]);
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Open dialog' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  expect(await analyze()).toEqual([]);
  await page.keyboard.press('Escape');

  await expect(page.getByRole('button', { name: 'Open dialog' })).toBeFocused();
});
