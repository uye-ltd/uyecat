import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@tests/support';

const table = async () => screen.findByRole('region', { name: 'Tracks' });
const rows = (found: HTMLElement) => within(found).getAllByRole('row').slice(1);

describe('the list of tracks', () => {
  it('reads a page at a time and searches', async () => {
    const user = userEvent.setup();
    renderApp('/tracks');

    const list = await table();
    expect(rows(list)).toHaveLength(50);
    expect(await screen.findByText('291,830 tracks, 50 shown')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => {
      expect(rows(list)).toHaveLength(60);
    });

    const search = screen.getByRole('searchbox', { name: 'Search tracks' });
    await user.type(search, 'tidewater');
    await waitFor(async () => {
      expect(rows(await table())).toHaveLength(1);
    });
    await user.clear(search);
    await user.type(search, 'zzz{Enter}');
    expect(await screen.findByText('No tracks match')).toBeInTheDocument();
  });
});

describe('the page of a track', () => {
  it('tells its source tracks and where it appears', async () => {
    renderApp('/tracks/1');

    expect(await screen.findByRole('heading', { name: 'Tidewater', level: 1 })).toBeVisible();
    expect(screen.getByText(/ISRC ZZAAA2600001/)).toBeInTheDocument();
    const sources = await screen.findByRole('region', { name: 'Source tracks' });
    expect(sources).toHaveTextContent('Matched by ISRC');
    expect(sources).toHaveTextContent('bandcamp:track:7');
    const appears = screen.getByRole('region', { name: 'Releases that list it' });
    expect(within(appears).getByRole('link', { name: 'Low Tide' })).toHaveAttribute(
      'href',
      '/releases/101',
    );
    expect(screen.getByRole('link', { name: 'Glass Orchard' })).toBeInTheDocument();
  });

  it.each(['/tracks/999', '/tracks/nothing'])('says that %s leads nowhere', async (path) => {
    renderApp(path);
    expect(await screen.findByRole('heading', { name: 'No such track' })).toBeVisible();
  });
});
