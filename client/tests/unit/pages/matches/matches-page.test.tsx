import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createOverview } from '@/shared/mocks/overview-data';
import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const decisions = () => screen.findByRole('group', { name: 'Decision' });
const left = (count: number) => screen.findByText(new RegExp(`^${String(count)} left to decide`));
const decided = () => screen.getByRole('region', { name: 'Decided' });

describe('the review of matches', () => {
  it('shows a pair with what helps to decide it', async () => {
    renderApp('/matches');

    const first = await screen.findByRole('region', { name: 'First record, Spotify' });
    expect(await within(first).findByText('Night Harbour Records')).toBeInTheDocument();
    const second = screen.getByRole('region', { name: 'Second record, Discogs' });
    expect(second).toHaveTextContent('Discogs data of');
    expect(await within(second).findByText('Norway')).toBeInTheDocument();
    expect(screen.getByText('Matched by name · score 0.90')).toBeInTheDocument();
    expect(await left(4)).toBeInTheDocument();
  });

  it('decides, skips and takes back with the keys', async () => {
    const user = userEvent.setup();
    renderApp('/matches');
    await decisions();
    await screen.findByText('Matched by name · score 0.90');

    await user.keyboard('s');
    expect(await screen.findByText('Matched by name · score 0.80')).toBeInTheDocument();
    expect(await left(3)).toBeInTheDocument();
    expect(await within(decided()).findByText('Same')).toBeInTheDocument();

    await user.keyboard('d');
    expect(await screen.findByText('Matched by name · score 0.70')).toBeInTheDocument();
    await user.keyboard('n');
    expect(await screen.findByText('Matched by name · score 0.60')).toBeInTheDocument();
    expect(await left(2)).toHaveTextContent('1 of them skipped');

    // The skip first, then the decision before it.
    await user.keyboard('u');
    expect(await screen.findByText('Matched by name · score 0.70')).toBeInTheDocument();
    await user.keyboard('u');
    expect(await screen.findByText('Matched by name · score 0.80')).toBeInTheDocument();
    expect(await left(3)).toBeInTheDocument();
    await waitFor(() => {
      expect(within(decided()).queryByText('Different')).not.toBeInTheDocument();
    });
  });

  it('leaves the keys alone while a field or a dialog has the focus', async () => {
    const user = userEvent.setup();
    renderApp('/matches');
    await screen.findByText('Matched by name · score 0.90');
    const field = document.createElement('input');
    document.body.append(field);
    field.focus();

    await user.keyboard('sdnu');
    expect(field).toHaveValue('sdnu');
    expect(screen.getByText('Matched by name · score 0.90')).toBeInTheDocument();
    field.remove();
  });

  it('keeps the pair when a decision is refused', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(
      http.post(`${API}/matches/decisions`, () => problem(409, 'conflict', 'already decided')),
    );
    renderApp('/matches', dependencies);
    await screen.findByText('Matched by name · score 0.90');

    await user.click(screen.getByRole('button', { name: /^Same/ }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByText('Matched by name · score 0.90')).toBeInTheDocument();
  });

  it('narrows to one kind, and ends when nothing is left', async () => {
    const user = userEvent.setup();
    renderApp('/matches?kind=label');
    await screen.findByText('Matched by name · score 0.70');
    expect(screen.getByRole('button', { name: 'Labels' })).toHaveAttribute('aria-pressed', 'true');

    await user.keyboard('n');
    expect(await screen.findByText('Nothing left to review')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Same/ })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Editions' }));
    expect(await screen.findByText('Matched by name · score 0.60')).toBeInTheDocument();
  });

  it('undoes a decision from the list', async () => {
    const user = userEvent.setup();
    renderApp('/matches');
    await screen.findByText('Matched by name · score 0.90');
    await user.keyboard('d');

    await user.click(await screen.findByRole('button', { name: /^Undo the decision about/ }));
    expect(await screen.findByText('No decisions yet.')).toBeInTheDocument();
  });

  it('asks for a build', async () => {
    const user = userEvent.setup();
    renderApp('/matches');
    const build = await screen.findByRole('button', { name: 'Build now' });

    await user.click(build);
    expect(screen.getByText(/takes effect with the next catalog build/)).toBeInTheDocument();
  });

  it.each([
    [{ running_since: '2026-12-01T10:00:00Z' }, /^The catalog is being built/],
    [{ requested_at: '2026-12-01T10:00:00Z' }, 'A build is asked for and waits for a worker.'],
    [{ built_at: null }, 'The catalog has not been built yet.'],
    [{ built_at: '2026-12-01T10:00:00Z', due: true }, /It is behind: new data is stored/],
    [{ built_at: '2026-12-01T10:00:00Z', error: 'out of room' }, /Up to date\.$/],
  ])('says where the build stands: %o', async (state, words) => {
    const dependencies = mockDependencies();
    const overview = createOverview([]);
    const build = {
      ...overview.build,
      running_since: null,
      requested_at: null,
      due: false,
      error: null,
      ...state,
    };
    server.use(http.get(`${API}/overview`, () => HttpResponse.json({ ...overview, build })));
    renderApp('/matches', dependencies);
    expect(await screen.findByText(words)).toBeInTheDocument();
  });

  it('describes two releases by their editions and tracks', async () => {
    const dependencies = mockDependencies();
    const side = (key: string) => ({
      key,
      url: null,
      name: null,
      artists: null,
      year: null,
      fetched_at: null,
    });
    const pair = {
      kind: 'group',
      first: side('spotify:a'),
      second: side('bandcamp:b'),
    };
    server.use(
      http.get(`${API}/matches`, () =>
        HttpResponse.json({
          items: [{ ...pair, method: 'shared_titles', confidence: 0.5 }],
          total: 1,
          next_cursor: null,
        }),
      ),
      http.get(`${API}/matches/side`, () =>
        HttpResponse.json({
          sources: ['spotify'],
          discogs_fetched_at: null,
          entry_id: 101,
          name: 'Slow Weather',
          releases: 0,
          sample: [],
          artists: [],
          labels: [],
          countries: [],
          formats: ['Vinyl'],
          barcodes: ['0000000000000'],
          type: 'album',
          year: 2025,
          editions: 3,
          tracks: [{ number: 'A1', title: 'Ebb', duration_ms: 61_000 }],
        }),
      ),
      http.get(`${API}/matches/decisions`, () =>
        HttpResponse.json({
          items: [
            { ...pair, decision: 'reject', decided_at: '2026-12-01T10:00:00Z', applied: true },
          ],
          next_cursor: null,
        }),
      ),
    );
    renderApp('/matches', dependencies);

    const first = await screen.findByRole('region', { name: 'First record, Spotify' });
    expect(first).toHaveTextContent('Not stored');
    expect(await within(first).findByRole('list', { name: 'Tracks' })).toHaveTextContent('Ebb');
    expect(first).toHaveTextContent('Editions3');
    expect(first).toHaveTextContent('Vinyl');
    expect(within(first).getByRole('link', { name: 'Open in the catalog' })).toBeInTheDocument();
    expect(await within(decided()).findByText(/applied$/)).toBeInTheDocument();
  });
});
