import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@tests/support';

describe('the sections behind "More"', () => {
  it('opens one and closes the sheet', async () => {
    const user = userEvent.setup();
    renderApp('/');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    const sheet = screen.getByRole('dialog', { name: 'More sections' });

    await user.click(within(sheet).getByRole('link', { name: 'Matches' }));
    expect(await screen.findByRole('heading', { name: 'Matches', level: 1 })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'More' })).toHaveAttribute('data-current');
  });
});
