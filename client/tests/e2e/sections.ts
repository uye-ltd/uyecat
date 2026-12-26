import type { Page } from '@playwright/test';

/** Goes to a section by its key, or on a phone through "More". */
export async function section(page: Page, name: RegExp): Promise<void> {
  const nav = page.getByRole('navigation', { name: 'Main' });
  await nav.getByRole('link', { name: /^Dashboard/ }).waitFor();
  const key = nav.getByRole('link', { name });
  if (await key.isVisible()) {
    await key.click();
    return;
  }
  await nav.getByRole('button', { name: 'More' }).click();
  await page.getByRole('navigation', { name: 'More sections' }).getByRole('link', { name }).click();
}
