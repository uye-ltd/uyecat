import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@tests/support';

const region = async (name: string) => screen.findByRole('region', { name });

describe('the page of a label', () => {
  it('tells its releases, its artists and where the data comes from', async () => {
    renderApp('/labels/1');
    expect(
      await screen.findByRole('heading', { name: 'Night Harbour Records', level: 1 }),
    ).toBeVisible();
    expect(await within(await region('Releases')).findByText('First Frost')).toBeInTheDocument();
    const artists = await region('Artists on the label');
    expect(within(artists).getByRole('link', { name: 'Glass Orchard' })).toHaveAttribute(
      'href',
      '/artists/1',
    );
    expect(await region('Completeness')).toHaveTextContent('4 releases stored');
    expect(await region('Where the data comes from')).toHaveTextContent(
      'Matched by a shared release',
    );
    // Nothing to load for a label whose sources record no listing.
    expect(screen.queryByRole('link', { name: 'Load what is missing' })).not.toBeInTheDocument();
  });

  it('says that an unknown id leads nowhere', async () => {
    renderApp('/labels/999');
    expect(await screen.findByRole('heading', { name: 'No such label' })).toBeVisible();
  });
});
