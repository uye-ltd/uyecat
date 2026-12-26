import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { installFakeSpotify } from '@/shared/mocks/fake-spotify';
import { problem } from '@/shared/mocks/problem';
import { createAllReleases, createReleaseDetail } from '@/shared/mocks/records-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const bar = () => screen.findByRole('complementary', { name: 'Player' });
const calls = () => window.fakeSpotify?.calls ?? [];

beforeEach(() => {
  installFakeSpotify();
});

afterEach(() => {
  delete window.Spotify;
  delete window.fakeSpotify;
  localStorage.clear();
});

async function playPlaylists() {
  const user = userEvent.setup();
  renderApp('/library?view=playlists');
  const [first] = await screen.findAllByRole('button', { name: /^Play / });
  await user.click(first!);
  const player = within(await bar());
  await player.findByRole('button', { name: 'Pause' });
  return { user, player };
}

describe('the player bar', () => {
  it('is there once something plays, stays while moving and closes', async () => {
    const { user, player } = await playPlaylists();

    expect(player.getByRole('link', { name: 'Demo track 1' })).toBeInTheDocument();
    expect(screen.getByText('Playing Demo track 1 by Demo Artist')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: /^Artists/ }));
    await screen.findByRole('heading', { level: 1, name: 'Artists' });
    const kept = within(await bar());
    await user.click(kept.getByRole('button', { name: 'Next track' }));
    await kept.findByRole('link', { name: 'Demo track 2' });
    await user.click(kept.getByRole('button', { name: 'Previous track' }));
    await user.click(kept.getByRole('button', { name: 'Pause' }));
    await user.click(kept.getByRole('button', { name: 'Play' }));
    await user.click(kept.getByRole('button', { name: 'Close the player' }));

    expect(screen.queryByRole('complementary', { name: 'Player' })).not.toBeInTheDocument();
    expect(calls()).toEqual(['connect', 'next', 'previous', 'pause', 'resume', 'disconnect']);
  });

  it('seeks when the slider is let go, and sets the volume', async () => {
    const { player } = await playPlaylists();
    const position = player.getByRole('slider', { name: 'Position' });

    fireEvent.change(position, { target: { value: '60' } });
    expect(calls()).not.toContain('seek:60000');
    expect(position).toHaveAttribute('aria-valuetext', '1:00 of 3:20');
    fireEvent.pointerUp(position);
    fireEvent.change(player.getByRole('slider', { name: 'Volume' }), { target: { value: '40' } });

    expect(calls()).toContain('seek:60000');
    expect(calls()).toContain('volume:0.4');
  });

  it('takes space and the arrows only while the page has the focus', async () => {
    const { user, player } = await playPlaylists();

    player.getByRole('button', { name: 'Close the player' }).focus();
    await user.keyboard('{ArrowRight}');
    expect(calls()).toEqual(['connect']);

    screen.getByRole('main').focus();
    await user.keyboard('{ArrowRight}');
    await user.keyboard('{ArrowLeft}');
    await user.keyboard(' ');
    await user.keyboard(' ');
    await user.keyboard('{Shift>} {/Shift}a');

    await vi.waitFor(() => {
      expect(calls()).toHaveLength(5);
    });
    expect(calls()[1]).toMatch(/^seek:1\d{4}$/);
    expect(calls().slice(3)).toEqual(['pause', 'resume']);
  });

  it('leads to the settings when the login does not allow playing', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(
      http.post(`${TEST_API}/api/v1/spotify/player-token`, () =>
        problem(409, 'spotify_player_scopes_missing', 'Log in again on the Settings page.'),
      ),
    );
    renderApp('/library?view=playlists', dependencies);
    const [first] = await screen.findAllByRole('button', { name: /^Play / });

    await user.click(first!);

    const player = within(await bar());
    expect(await player.findByRole('alert')).toHaveTextContent(
      'Log in again on the Settings page.',
    );
    expect(player.getByRole('link', { name: 'Open Settings' })).toHaveAttribute(
      'href',
      '/settings',
    );
    expect(player.getByRole('link', { name: 'Open in Spotify' })).toHaveAttribute(
      'href',
      expect.stringContaining('https://open.spotify.com/playlist/'),
    );
    expect(player.getByRole('button', { name: 'Next track' })).toBeDisabled();
  });
});

describe('the play keys of the pages', () => {
  it.each([
    ['/releases/101', /^Play (?!this)/],
    ['/releases/101', /^Play this edition/],
    ['/releases/101', /^Play Tidewater/],
    ['/library?view=tracks', /^Play /],
    ['/library?view=albums', /^Play /],
    ['/library?view=artists', /^Play popular/],
  ])('plays from %s', async (path, name) => {
    const user = userEvent.setup();
    renderApp(path);
    const [first] = await screen.findAllByRole('button', { name });

    await user.click(first!);

    expect(await within(await bar()).findByRole('button', { name: 'Pause' })).toBeInTheDocument();
  });
});

describe('what Spotify does not have', () => {
  it('leads from a release to its page at Bandcamp', async () => {
    const dependencies = mockDependencies();
    const [release] = createAllReleases();
    const detail = createReleaseDetail({ ...release!, id: 101 });
    const editions = detail.editions.map((edition) => ({
      ...edition,
      records: edition.records.map((record, place) => ({
        ...record,
        key: `bandcamp:album:${String(edition.id)}${String(place)}`,
        url: 'https://example.com/bandcamp/lowtide',
      })),
    }));
    server.use(
      http.get(`${TEST_API}/api/v1/releases/101`, () => HttpResponse.json({ ...detail, editions })),
    );

    renderApp('/releases/101', dependencies);

    expect(await screen.findByRole('link', { name: 'Listen at Bandcamp' })).toHaveAttribute(
      'href',
      'https://example.com/bandcamp/lowtide',
    );
    expect(screen.queryByRole('button', { name: /^Play / })).not.toBeInTheDocument();
  });
});
