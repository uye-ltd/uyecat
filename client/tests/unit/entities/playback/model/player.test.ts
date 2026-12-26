import { http, HttpResponse } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createHttpPlayerTokenRepository,
  createPlayer,
  positionAt,
  spotifyPage,
} from '@/entities/playback';
import type { Player, PlayerToken, PlayRequest } from '@/entities/playback';
import { createApiClient } from '@/shared/api';
import { installFakeSpotify } from '@/shared/mocks/fake-spotify';
import { CORS, createPlaybackHandlers } from '@/shared/mocks/playback-handlers';
import { problem as apiProblem } from '@/shared/mocks/problem';
import { server } from '@tests/support';

const PLAY = 'https://api.spotify.com/v1/me/player/play';
const ALBUM: PlayRequest = {
  context: 'spotify:album:a1',
  offset: 'spotify:track:t1',
  page: '/releases/1',
  trackPages: { 'spotify:track:t1': '/tracks/7' },
};

let sent: { token: string | null; body: unknown }[] = [];

const later = (access: string): PlayerToken => ({
  access_token: access,
  expires_at: new Date(Date.now() + 3_600_000).toISOString(),
});

/** Spotify accepts the start and plays, unless `status` says otherwise. */
function spotifyAnswers(...statuses: (number | [number, object])[]) {
  server.use(
    http.put(PLAY, async ({ request }) => {
      const body = (await request.json()) as object;
      sent.push({ token: request.headers.get('Authorization'), body });
      const next = statuses.shift() ?? 204;
      const [status, answer] = Array.isArray(next) ? next : [next, {}];
      if (status === 204) {
        window.fakeSpotify?.play(body);
        return new HttpResponse(null, { status, headers: CORS });
      }
      return HttpResponse.json(answer, { status, headers: CORS });
    }),
  );
}

function player(token = vi.fn(() => Promise.resolve(later('first')))): Player {
  return createPlayer({ token });
}

const status = (subject: Player, expected: string) =>
  vi.waitFor(() => {
    expect(subject.getState().status).toBe(expected);
  });

const problem = (subject: Player) =>
  vi.waitFor(() => {
    const found = subject.getState().problem;
    expect(found).not.toBeNull();
    return found;
  });

async function playing(subject = player()): Promise<Player> {
  subject.play(ALBUM);
  await status(subject, 'playing');
  return subject;
}

beforeEach(() => {
  sent = [];
  installFakeSpotify();
  server.use(...createPlaybackHandlers('http://localhost:3000'));
  spotifyAnswers();
});

afterEach(() => {
  delete window.Spotify;
  delete window.fakeSpotify;
  localStorage.clear();
  vi.useRealTimers();
});

describe('playing', () => {
  it('starts the album at the track and says what plays', async () => {
    const subject = await playing();

    expect(sent).toEqual([
      {
        token: 'Bearer first',
        body: { context_uri: 'spotify:album:a1', offset: { uri: 'spotify:track:t1' } },
      },
    ]);
    expect(subject.getState().track).toEqual({
      uri: 'spotify:track:t1',
      title: 'Demo track 1',
      artists: 'Demo Artist',
      cover: null,
      page: '/tracks/7',
    });
  });

  it('pauses, goes on, seeks and moves between tracks without asking Spotify again', async () => {
    const subject = await playing();

    subject.toggle();
    expect(subject.getState().status).toBe('paused');
    subject.toggle();
    await status(subject, 'playing');
    subject.seek(30);
    subject.next();
    await vi.waitFor(() => {
      expect(subject.getState().track?.title).toBe('Demo track 2');
    });
    // A track with no page of its own leads to what is played.
    expect(subject.getState().track?.page).toBe('/releases/1');
    subject.previous();
    subject.setVolume(0.5);

    expect(sent).toHaveLength(1);
    expect(window.fakeSpotify?.calls).toEqual([
      'connect',
      'pause',
      'resume',
      'seek:30000',
      'next',
      'previous',
      'volume:0.5',
    ]);
    expect(createPlayer({ token: vi.fn() }).getState().volume).toBe(0.5);
  });

  it('plays tracks of a list, and gives an artist no place to start at', async () => {
    const subject = player();
    subject.play({ uris: ['spotify:track:x', 'spotify:track:y'], page: '/library' });
    await status(subject, 'playing');
    subject.play({ context: 'spotify:artist:z', offset: 'spotify:track:x', page: '/artists/1' });
    await status(subject, 'playing');

    expect(sent.map(({ body }) => body)).toEqual([
      { uris: ['spotify:track:x', 'spotify:track:y'] },
      { context_uri: 'spotify:artist:z' },
    ]);
  });

  it('forgets everything on a reset, and asks for a token again', async () => {
    const token = vi.fn(() => Promise.resolve(later('first')));
    const subject = await playing(player(token));

    subject.reset();
    expect(subject.getState()).toMatchObject({ status: 'idle', request: null, track: null });
    subject.toggle();
    subject.next();
    await playing(subject);

    expect(token).toHaveBeenCalledTimes(2);
    expect(window.fakeSpotify?.calls).toContain('disconnect');
  });

  it('stays quiet when stopped while it starts', () => {
    const subject = player();

    subject.play(ALBUM);
    subject.toggle();

    expect(subject.getState().status).toBe('idle');
    expect(sent).toEqual([]);
  });
});

describe('the token', () => {
  it.each([
    ['spotify_player_scopes_missing', true],
    ['spotify_player_unreachable', false],
  ])('says what %s means and whether a login helps', async (code, settings) => {
    server.use(
      http.post('http://localhost:3000/api/v1/spotify/player-token', () =>
        apiProblem(409, code, 'In words.'),
      ),
    );
    const client = createApiClient({ baseUrl: 'http://localhost:3000' });
    const subject = createPlayer(createHttpPlayerTokenRepository(client));

    subject.play(ALBUM);

    expect(await problem(subject)).toEqual({ message: 'In words.', settings });
    // Nothing of Spotify is loaded without a token.
    expect(window.fakeSpotify?.calls).toEqual([]);
  });

  it('is replaced once when Spotify rejects it', async () => {
    const token = vi.fn().mockResolvedValueOnce(later('first')).mockResolvedValue(later('second'));
    spotifyAnswers(401);
    const subject = player(token);

    await playing(subject);

    expect(sent.map((one) => one.token)).toEqual(['Bearer first', 'Bearer second']);
  });

  it.each([
    ['is the same again', [401], ['first', 'first']],
    ['is rejected too', [401, 401], ['first', 'second']],
  ])('asks for a login when the new one %s', async (_, answers, tokens) => {
    const token = vi.fn(() => Promise.resolve(later(tokens.shift() ?? 'second')));
    spotifyAnswers(...answers);
    const subject = player(token);

    subject.play(ALBUM);

    expect(await problem(subject)).toMatchObject({ settings: true });
  });
});

describe('when Spotify refuses', () => {
  it.each([
    [[403, { error: { reason: 'PREMIUM_REQUIRED' } }], 'Spotify Premium is required.'],
    [[403, { error: { message: 'User not registered' } }], /Add this Spotify account/],
    [[403, { error: { message: 'Insufficient client scope' } }], /did not accept the login/],
    [[403, {}], /could not start playback \(403\)/],
    [[429, {}], /limiting requests/],
    [[500, {}], /could not start playback \(500\)/],
  ] as const)('says why: %o', async (answer, words) => {
    spotifyAnswers([answer[0], answer[1]]);
    const subject = player();

    subject.play(ALBUM);

    expect((await problem(subject))?.message).toMatch(words);
    expect(subject.getState().status).toBe('idle');
    expect(sent).toHaveLength(1);
  });

  it('waits for a new device to be known', async () => {
    spotifyAnswers(404);

    await playing();

    expect(sent).toHaveLength(2);
  });

  it('says that it cannot be reached', async () => {
    server.use(http.put(PLAY, () => HttpResponse.error()));
    const subject = player();

    subject.play(ALBUM);

    expect((await problem(subject))?.message).toMatch(/Could not reach Spotify/);
  });
});

describe('what the SDK reports', () => {
  it.each([
    ['initialization_error', {}, /This browser cannot play/, false],
    ['account_error', {}, /Premium is required/, false],
    ['authentication_error', {}, /did not accept the login/, true],
    ['not_ready', {}, /lost its connection/, false],
    ['playback_error', { message: 'broken' }, /could not play this track/, false],
    ['player_state_changed', null, /another device/, false],
  ])('%s ends playback in plain words', async (event, value, words, settings) => {
    const subject = await playing();

    window.fakeSpotify?.emit(event, value);

    expect(await problem(subject)).toEqual({ message: expect.stringMatching(words), settings });
    expect(subject.getState().status).toBe('idle');
  });

  it('keeps playing when a pause found nothing to pause', async () => {
    const subject = await playing();

    window.fakeSpotify?.emit('playback_error', { message: 'no list was loaded' });

    expect(subject.getState().problem).toBeNull();
  });

  it('lets a blocked start be pressed through', async () => {
    const subject = await playing();

    window.fakeSpotify?.emit('autoplay_failed', null);
    expect(subject.getState()).toMatchObject({ status: 'paused', problem: { settings: false } });
    subject.toggle();
    await status(subject, 'playing');

    expect(subject.getState().problem).toBeNull();
  });

  it('starts again from the track where it failed', async () => {
    const subject = await playing();
    window.fakeSpotify?.emit('player_state_changed', null);

    subject.toggle();
    await status(subject, 'playing');

    expect(sent).toHaveLength(2);
    expect(sent[1]?.body).toMatchObject({ offset: { uri: 'spotify:track:t1' } });
  });

  it('gives up on a start that plays nothing', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server.use(http.put(PLAY, () => new HttpResponse(null, { status: 204, headers: CORS })));
    const subject = player();
    subject.play(ALBUM);
    await vi.advanceTimersByTimeAsync(11_000);

    expect((await problem(subject))?.message).toMatch(/did not start playing/);
  });
});

describe('the arithmetic of the bar', () => {
  it('counts the time only while something plays, and no further than the end', () => {
    const at = { ...player().getState(), position: 10, at: 1000, duration: 12 };

    expect(positionAt({ ...at, status: 'paused' }, 9000)).toBe(10);
    expect(positionAt({ ...at, status: 'playing' }, 2000)).toBe(11);
    expect(positionAt({ ...at, status: 'playing' }, 9000)).toBe(12);
  });

  it.each([
    [{ offset: 'spotify:track:t', page: '' }, 'https://open.spotify.com/track/t'],
    [{ context: 'spotify:album:a', page: '' }, 'https://open.spotify.com/album/a'],
    [{ uris: ['spotify:track:u'], page: '' }, 'https://open.spotify.com/track/u'],
    [{ page: '' }, 'https://open.spotify.com/'],
  ])('links %o to Spotify', (request, url) => {
    expect(spotifyPage(request)).toBe(url);
  });
});
