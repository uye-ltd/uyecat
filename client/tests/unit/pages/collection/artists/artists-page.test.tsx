import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createArtistDetail, createArtists } from '@/shared/mocks/catalog-data';
import { createStatistics } from '@/shared/mocks/collection-data';
import { createOverview } from '@/shared/mocks/overview-data';
import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const table = async (name = 'Artists') => screen.findByRole('region', { name });
const rows = (region: HTMLElement) => within(region).getAllByRole('row').slice(1);

async function choose(user: ReturnType<typeof userEvent.setup>, field: string, option: string) {
  await user.click(screen.getByRole('combobox', { name: field }));
  await user.click(await screen.findByRole('option', { name: option }));
}

/** The queries of the list requests, as they are made. */
function asked(path: 'artists' | 'labels'): URLSearchParams[] {
  const queries: URLSearchParams[] = [];
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url);
    if (url.pathname === `/api/v1/${path}`) {
      queries.push(url.searchParams);
    }
  });
  return queries;
}

describe('the list of artists', () => {
  it('shows what each source has given, a page at a time', async () => {
    const user = userEvent.setup();
    renderApp('/artists');

    const list = await table();
    expect(rows(list)).toHaveLength(50);
    expect(await screen.findByText('12,412 artists, 50 shown')).toBeInTheDocument();
    const [first] = rows(list);
    expect(first).toHaveTextContent('Glass Orchard');
    expect(first).toHaveTextContent('8 of 12');
    expect(first).toHaveTextContent('Followed, 3 saved tracks');
    expect(first).toHaveTextContent('data of');
    expect(list).toHaveTextContent('not linked');
    expect(list).toHaveTextContent('Earlier: followed');

    await user.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => {
      expect(rows(list)).toHaveLength(63);
    });
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();
  });

  it('keeps its search, filters and order in the address', async () => {
    const user = userEvent.setup();
    const queries = asked('artists');
    renderApp('/artists?sort=releases&source=nothing');
    await table();
    expect(queries.at(-1)?.get('sort')).toBe('releases');
    expect(queries.at(-1)?.has('source')).toBe(false);

    await choose(user, 'Source', 'Bandcamp');
    await choose(user, 'Library', 'In my library');
    await waitFor(() => {
      expect(queries.at(-1)?.get('library')).toBe('saved');
    });
    expect(queries.at(-1)?.get('source')).toBe('bandcamp');
    expect(await screen.findByText('2 shown')).toBeInTheDocument();

    await choose(user, 'Order', 'Recently added');
    await choose(user, 'Completeness', 'Not collected');
    expect(await screen.findByText('No artists match')).toBeInTheDocument();
  });

  it('searches as one types, and "/" reaches the field', async () => {
    const user = userEvent.setup();
    renderApp('/artists');
    await table();
    await user.keyboard('/');
    const field = screen.getByRole('searchbox', { name: 'Search artists' });
    expect(field).toHaveFocus();
    await user.type(field, 'night');
    expect(await screen.findByText('1 shown')).toBeInTheDocument();
    await user.clear(field);
    await user.type(field, 'paper{Enter}');
    await waitFor(async () => {
      expect(rows(await table())[0]).toHaveTextContent('Paper Lanterns');
    });
  });

  it('says so while the catalog has not been built', async () => {
    const dependencies = mockDependencies();
    const overview = createOverview([]);
    server.use(
      http.get(`${API}/artists`, () => HttpResponse.json({ items: [], next_cursor: null })),
      http.get(`${API}/overview`, () =>
        HttpResponse.json({
          ...overview,
          build: { ...overview.build, built_at: null, running_since: '2026-05-01T10:00:00Z' },
        }),
      ),
      http.get(`${API}/statistics`, () => HttpResponse.json(createStatistics())),
    );
    renderApp('/artists', dependencies);
    expect(await screen.findByText('The catalog has not been built yet')).toBeInTheDocument();
    expect(screen.getByText(/The first build has been running since/)).toBeInTheDocument();
  });

  it('reports a failure, of the list and of a further page', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(
      http.get(`${API}/artists`, ({ request }) =>
        new URL(request.url).searchParams.has('cursor')
          ? problem(500, 'error', 'the database is away')
          : undefined,
      ),
    );
    renderApp('/artists', dependencies);
    await user.click(await screen.findByRole('button', { name: 'Load more' }));
    expect(await screen.findAllByText(/the database is away/)).not.toHaveLength(0);
  });
});

describe('the list of labels', () => {
  it('lists labels with what the library has of them', async () => {
    const queries = asked('labels');
    renderApp('/labels?library=followed');
    const list = await table('Labels');
    // A label is not followed, so the address does not ask for it.
    expect(queries.at(-1)?.has('library')).toBe(false);
    expect(rows(list)).toHaveLength(2);
    expect(list).toHaveTextContent('2 saved albums');
  });
});

describe('an artist known only from releases', () => {
  it('says how many releases are known, not that none are stored', async () => {
    const dependencies = mockDependencies();
    const [first] = createArtists();
    const found = {
      ...first!,
      coverage: [
        {
          source: 'spotify' as const,
          state: 'not_collected' as const,
          stored: 0,
          listed: null,
          missing: null,
          known: 2,
        },
      ],
    };
    const detail = createArtistDetail(found);
    server.use(
      http.get(`${API}/artists`, () => HttpResponse.json({ items: [found], next_cursor: null })),
      http.get(`${API}/artists/1`, () =>
        HttpResponse.json({
          ...detail,
          completeness: [
            {
              ...detail.completeness[0]!,
              state: 'not_collected',
              releases_stored: 0,
              releases_listed: null,
              releases_missing: null,
              releases_known: 2,
            },
          ],
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp('/artists', dependencies);
    const list = await table();
    expect(list).toHaveTextContent('2 known');
    await user.click(within(list).getByRole('link', { name: 'Glass Orchard' }));
    const completeness = await screen.findByRole('region', { name: 'Completeness' });
    expect(completeness).toHaveTextContent('Not collected in full');
    expect(completeness).toHaveTextContent('2 releases known from other releases');
  });
});
