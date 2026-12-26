import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@tests/support';

describe('the component samples', () => {
  it('choose several sources and keep them in the sentence', async () => {
    renderApp('/_kit');
    const sources = await screen.findByRole('combobox', { name: /Sources/ });

    await userEvent.click(sources);
    await userEvent.click(await screen.findByRole('option', { name: 'Discogs' }));

    expect(sources).toHaveTextContent('Spotify, Discogs');
  });

  it('fill the other fields of the form', async () => {
    renderApp('/_kit');
    await userEvent.type(await screen.findByRole('textbox', { name: 'Artist' }), 'Paper');
    await userEvent.click(screen.getByRole('checkbox', { name: 'Track details' }));
    await userEvent.click(screen.getByRole('radio', { name: 'Weekly' }));
    await userEvent.click(screen.getByRole('combobox', { name: /Which releases/ }));
    await userEvent.click(await screen.findByRole('option', { name: 'All albums' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Find an artist' }), 'harb');
    await userEvent.click(await screen.findByRole('option', { name: 'Night Harbour' }));

    expect(screen.getByRole('textbox', { name: 'Artist' })).toHaveValue('Paper');
    expect(screen.getByRole('checkbox', { name: 'Track details' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'Weekly' })).toBeChecked();
  });

  it('open and close the dialogs and send a toast', async () => {
    renderApp('/_kit');

    await userEvent.click(await screen.findByRole('button', { name: 'Open dialog' }));
    await userEvent.click(screen.getByRole('button', { name: 'Use this one' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel job' }));
    const confirm = await screen.findByRole('alertdialog');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel job' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Show toast' }));

    expect(await screen.findByText('Job added')).toBeInTheDocument();
  });
});
