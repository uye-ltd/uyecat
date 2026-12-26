import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp, server } from '@tests/support';

const region = async (name: string) => screen.findByRole('region', { name });

describe('my library', () => {
  it('tells how much there is, how much is collected, and what was removed', async () => {
    const user = userEvent.setup();
    renderApp('/library');

    const summary = await region('Spotify library');
    const followed = await within(summary).findByRole('listitem', { name: 'Followed artists' });
    expect(followed).toHaveTextContent('1 with the whole catalogue collected, 1 removed since');
    const list = await region('Followed artists');
    expect(within(list).getByRole('link', { name: 'Glass Orchard' })).toBeInTheDocument();
    expect(within(list).getByRole('link', { name: 'Load Harbour Lights' })).toBeInTheDocument();

    expect(screen.queryByRole('region', { name: 'Artists no longer followed' })).toBeNull();
    await user.click(screen.getByText('Removed since (1)'));
    expect(await region('Artists no longer followed')).toHaveTextContent('Paper Lanterns');
  });

  it('lists albums, tracks and playlists, and keeps the view in the address', async () => {
    const user = userEvent.setup();
    renderApp('/library?view=albums');

    const albums = await region('Saved albums');
    expect(within(albums).getByRole('link', { name: 'Low Tide' })).toHaveAttribute(
      'href',
      '/releases/101',
    );
    expect(albums).toHaveTextContent('2 of 2');

    await user.click(screen.getByRole('tab', { name: 'Tracks' }));
    const tracks = await region('Saved tracks');
    expect(within(tracks).getByRole('link', { name: 'Tidewater' })).toBeInTheDocument();
    expect(within(tracks).queryByRole('link', { name: 'Salt Marsh' })).toBeNull();

    await user.click(screen.getByRole('tab', { name: 'Playlists' }));
    const playlists = await region('Playlists');
    expect(playlists).toHaveTextContent('out of date');
    await user.click(within(playlists).getByRole('link', { name: 'Morning Walk' }));

    expect(await screen.findByRole('heading', { name: 'Morning Walk', level: 1 })).toBeVisible();
    expect(screen.getByText('The newest version is stored')).toBeInTheDocument();
    expect(await region('Tracks of the playlist')).toHaveTextContent('Salt Marsh');
  });

  it.each([
    'Collect releases by artists of followed artists',
    'Collect releases by artists of saved albums',
    'Collect releases by artists of saved tracks',
    'Collect releases by artists of playlists',
  ])('previews the job of “%s” without starting it', async (name) => {
    const user = userEvent.setup();
    const posted: string[] = [];
    server.events.on('request:start', ({ request }) => {
      if (request.method === 'POST') {
        posted.push(new URL(request.url).pathname);
      }
    });
    renderApp('/library');
    await user.click(await screen.findByRole('link', { name }));

    expect(await screen.findByRole('listitem', { name: 'Spotify' })).toHaveTextContent('Requests');
    expect(screen.getByRole('button', { name: 'Start job' })).toBeInTheDocument();
    expect(posted).not.toContain('/api/v1/jobs');
  });

  it('previews the job of one playlist', async () => {
    const user = userEvent.setup();
    renderApp('/library/playlists/quiet');
    expect(await screen.findByText('No tracks of it are stored.')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Collect releases by its artists' }));
    expect(await screen.findByRole('listitem', { name: 'Spotify' })).toHaveTextContent('Requests');
  });

  it('says that a playlist is not stored', async () => {
    renderApp('/library/playlists/nothing');
    expect(await screen.findByRole('heading', { name: 'No such playlist' })).toBeVisible();
  });
});
