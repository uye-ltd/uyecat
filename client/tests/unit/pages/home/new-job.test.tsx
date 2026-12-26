import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import type { JobCreate } from '@/shared/api';
import { createOverview } from '@/shared/mocks/overview-data';
import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const form = async () => screen.findByRole('region', { name: 'New job' });

async function choose(user: ReturnType<typeof userEvent.setup>, field: string, option: string) {
  await user.click(screen.getByRole('combobox', { name: field }));
  await user.click(await screen.findByRole('option', { name: option }));
}

async function preview(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.type(await screen.findByRole('textbox', { name: 'Artist name or link' }), name);
  await user.click(screen.getByRole('button', { name: 'Preview' }));
}

describe('a new job', () => {
  it('is previewed, corrected and queued', async () => {
    const user = userEvent.setup();
    let created: JobCreate | undefined;
    server.events.on('request:start', ({ request }) => {
      if (request.method === 'POST' && request.url === `${API}/jobs`) {
        void request
          .clone()
          .json()
          .then((body) => {
            created = body as JobCreate;
          });
      }
    });
    renderApp('/');

    await preview(user, 'Glass Orchard');

    const spotify = await screen.findByRole('listitem', { name: 'Spotify' });
    expect(spotify).toHaveTextContent('184,200 followers · ambient, electronica');
    expect(await within(spotify).findByText('Requests: about 42')).toBeVisible();
    expect(await form()).toHaveTextContent('At least 1,282 requests, 21 min.');

    await user.click(screen.getByRole('button', { name: 'Change the match on Spotify' }));
    await user.click(screen.getByRole('button', { name: 'Choose Glass Orchard' }));
    await waitFor(() => {
      expect(screen.getByRole('listitem', { name: 'Spotify' })).toHaveTextContent('37 followers');
    });

    await user.click(screen.getByRole('radio', { name: 'Weekly' }));
    await user.click(await screen.findByRole('button', { name: 'Start job' }));

    expect((await screen.findAllByText('Job queued')).length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(created).toMatchObject({
        goal: 'artist_releases',
        repeat: 'week',
        subjects: { spotify: { key: 'sp-2' }, discogs: { key: '101' } },
        estimated_requests: { spotify: 42, discogs: 1240 },
      });
    });
    await user.click(screen.getByRole('button', { name: 'Open the job' }));
    expect(
      await screen.findByRole('heading', { name: 'All releases by artist Glass Orchard' }),
    ).toBeVisible();
  });

  it('asks for the price again after a change of its options', async () => {
    const user = userEvent.setup();
    renderApp('/');
    await preview(user, 'Glass Orchard');
    await screen.findByRole('button', { name: 'Start job' });

    await user.click(screen.getByRole('checkbox', { name: 'ISRC of every track' }));

    expect(screen.queryByRole('button', { name: 'Start job' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Update the price' }));
    expect(await screen.findByRole('button', { name: 'Start job' })).toBeVisible();
  });

  it('searches one source for another name', async () => {
    const user = userEvent.setup();
    renderApp('/');
    await preview(user, 'Glass Orchard');
    await user.click(await screen.findByRole('button', { name: 'Change the match on Discogs' }));
    const dialog = screen.getByRole('dialog');

    await user.type(within(dialog).getByRole('textbox'), 'nobody{Enter}');
    expect(await within(dialog).findByText('Nothing found.')).toBeVisible();
    await user.clear(within(dialog).getByRole('textbox'));
    await user.type(within(dialog).getByRole('textbox'), 'Orchard{Enter}');
    await user.click(await within(dialog).findByRole('button', { name: /Choose Orchard \(2\)/ }));

    await waitFor(() => {
      expect(screen.getByRole('listitem', { name: 'Discogs' })).toHaveTextContent('Orchard (2)');
    });
  });

  it('goes on without a source that cannot answer', async () => {
    const dependencies = mockDependencies();
    const later = new Date(Date.now() + 3_600_000).toISOString();
    server.use(
      http.post(`${API}/preview/candidates`, () =>
        HttpResponse.json({
          items: [
            {
              source: 'spotify',
              found: [],
              problem: { kind: 'quota', message: 'refused', retry_at: later },
            },
            {
              source: 'discogs',
              found: [],
              problem: { kind: 'login', message: 'no token', retry_at: null },
            },
          ],
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp('/', dependencies);

    await preview(user, 'Glass Orchard');

    expect(await screen.findByRole('listitem', { name: 'Spotify' })).toHaveTextContent(
      /Refuses requests until .* Left out of the job/,
    );
    expect(screen.getByRole('listitem', { name: 'Discogs' })).toHaveTextContent(
      'No login or token: no token.',
    );
    expect(await form()).toHaveTextContent('No source found it');
  });

  it('prices a job about the library without asking for a name', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.post(`${API}/preview/cost`, () =>
        HttpResponse.json({
          items: [
            {
              source: 'spotify',
              requests: null,
              at_least: false,
              seconds: null,
              problem: null,
              hidden: false,
            },
          ],
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp('/', dependencies);
    await form();
    await screen.findByRole('combobox', { name: 'What to collect' });

    await choose(user, 'What to collect', 'All artists');
    await choose(user, 'Of whom', 'in my own playlists');
    await choose(user, 'Of whom', 'I follow');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByRole('listitem', { name: 'Spotify' })).toHaveTextContent(
      'Your library',
    );
    expect(await form()).toHaveTextContent('The cost on Spotify is not known');
  });

  it('asks before collecting something that is hidden', async () => {
    const dependencies = mockDependencies();
    let started = 0;
    server.use(
      http.post(`${API}/preview/cost`, () =>
        HttpResponse.json({
          items: [
            {
              source: 'spotify',
              requests: 4,
              at_least: false,
              seconds: 2,
              problem: null,
              hidden: true,
            },
          ],
        }),
      ),
      http.post(`${API}/jobs`, () => {
        started += 1;
        return HttpResponse.json({}, { status: 500 });
      }),
    );
    const user = userEvent.setup();
    renderApp('/', dependencies);
    await form();
    await screen.findByRole('combobox', { name: 'What to collect' });
    await choose(user, 'What to collect', 'All artists');
    await choose(user, 'Of whom', 'in my own playlists');
    await choose(user, 'Of whom', 'I follow');
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByText(/You have hidden this on Spotify/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Start job' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Collect something you have hidden?' });
    expect(started).toBe(0);
    await user.click(within(dialog).getByRole('button', { name: 'Start anyway' }));
    await waitFor(() => {
      expect(started).toBe(1);
    });
  });

  it('shows options of numbers and sources of a label', async () => {
    const user = userEvent.setup();
    renderApp('/');
    await screen.findByRole('combobox', { name: 'What to collect' });

    await choose(user, 'Of whom', 'on the label');
    await user.type(screen.getByRole('spinbutton', { name: 'From year' }), '1999');
    await user.type(screen.getByRole('spinbutton', { name: 'To year' }), '2');
    await user.clear(screen.getByRole('spinbutton', { name: 'To year' }));
    await user.click(screen.getByRole('combobox', { name: 'Sources' }));
    await user.click(await screen.findByRole('option', { name: 'Bandcamp' }));

    expect(screen.getByRole('textbox', { name: 'Label name or link' })).toBeVisible();
  });

  it('sets release groups, never none, and whose releases', async () => {
    const user = userEvent.setup();
    renderApp('/');
    await screen.findByRole('combobox', { name: 'What to collect' });

    for (const name of ['Singles and EPs', 'Compilations', 'Albums']) {
      await user.click(screen.getByRole('checkbox', { name }));
    }
    expect(screen.getByRole('checkbox', { name: 'Albums' })).toBeChecked();
    expect(screen.getByRole('combobox', { name: 'What to collect' })).toHaveTextContent(
      'All albums',
    );
    await user.click(screen.getByRole('checkbox', { name: 'Appears on' }));
    expect(screen.getByRole('combobox', { name: 'What to collect' })).toHaveTextContent(
      'Chosen releases',
    );

    await choose(user, 'Of whom', 'by the artists on my saved albums');
    await user.click(screen.getByRole('radio', { name: 'All artists credited' }));
    expect(screen.getByRole('radio', { name: 'All artists credited' })).toBeChecked();
    await user.click(screen.getByRole('radio', { name: 'Monthly' }));
    await user.click(screen.getByRole('radio', { name: 'Never' }));
    expect(screen.getByRole('radio', { name: 'Never' })).toBeChecked();
  });

  it('keeps the dialog of a source that cannot be asked again', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    renderApp('/', dependencies);
    await preview(user, 'Glass Orchard');
    server.use(
      http.post(`${API}/preview/candidates`, () =>
        HttpResponse.json({
          items: [
            {
              source: 'spotify',
              found: [],
              problem: { kind: 'error', message: 'it is down', retry_at: null },
            },
          ],
        }),
      ),
    );
    await user.click(await screen.findByRole('button', { name: 'Change the match on Spotify' }));
    const dialog = screen.getByRole('dialog');

    await user.click(within(dialog).getByRole('button', { name: 'Search' }));
    await user.type(within(dialog).getByRole('textbox'), 'again{Enter}');

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('it is down');
    await user.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('says why a source could not price', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.post(`${API}/preview/cost`, () =>
        HttpResponse.json({
          items: [
            {
              source: 'spotify',
              requests: null,
              at_least: false,
              hidden: false,
              seconds: null,
              problem: { kind: 'error', message: 'it is down', retry_at: null },
            },
            {
              source: 'discogs',
              requests: 3,
              at_least: false,
              seconds: null,
              problem: null,
              hidden: false,
            },
          ],
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp('/', dependencies);

    await preview(user, 'Glass Orchard');

    expect(await screen.findByText('Could not answer: it is down.')).toBeVisible();
    expect(screen.getByRole('listitem', { name: 'Discogs' })).toHaveTextContent('Time: unknown');
    expect(await form()).toHaveTextContent(
      'At least 3 requests, under a minute. The cost on Spotify is not known.',
    );
  });

  it('says why it could not be queued', async () => {
    const dependencies = mockDependencies();
    server.use(http.post(`${API}/jobs`, () => problem(422, 'invalid', 'give both years')));
    const user = userEvent.setup();
    renderApp('/', dependencies);
    await preview(user, 'Glass Orchard');

    await user.click(await screen.findByRole('button', { name: 'Start job' }));

    expect(await screen.findByText('give both years')).toBeVisible();
  });

  it('offers to load the form again', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/goals`, () => problem(503, 'database_unavailable', 'No database'), {
        once: true,
      }),
    );
    const user = userEvent.setup();
    renderApp('/', dependencies);

    await user.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByRole('combobox', { name: 'What to collect' })).toBeVisible();
  });
});

describe('a fresh install', () => {
  it('says what to do first', async () => {
    const dependencies = mockDependencies();
    const overview = createOverview([]);
    server.use(
      http.get(`${API}/overview`, () =>
        HttpResponse.json({ ...overview, build: { ...overview.build, built_at: null } }),
      ),
      http.get(`${API}/releases`, () => HttpResponse.json({ items: [], next_cursor: null })),
    );

    renderApp('/', dependencies);

    expect(await screen.findByRole('region', { name: 'Running and queued' })).toHaveTextContent(
      'Nothing is collected yet',
    );
    expect(await screen.findByText('No releases in the catalog yet.')).toBeVisible();
  });
});
