import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp, server } from '@tests/support';

const table = async () => screen.findByRole('region', { name: 'Releases' });
const rows = (found: HTMLElement) => within(found).getAllByRole('row').slice(1);

async function choose(user: ReturnType<typeof userEvent.setup>, field: string, option: string) {
  await user.click(screen.getByRole('combobox', { name: field }));
  await user.click(await screen.findByRole('option', { name: option }));
}

/** The queries of the list requests, as they are made. */
function asked(): URLSearchParams[] {
  const queries: URLSearchParams[] = [];
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url);
    if (url.pathname === '/api/v1/releases') {
      queries.push(url.searchParams);
    }
  });
  return queries;
}

describe('the list of releases', () => {
  it('reads a page at a time, by name', async () => {
    const user = userEvent.setup();
    renderApp('/releases');

    const list = await table();
    expect(rows(list)).toHaveLength(50);
    expect(await screen.findByText('41,906 releases, 50 shown')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => {
      expect(rows(list)).toHaveLength(67);
    });
    expect(within(list).getByRole('link', { name: 'Low Tide' })).toHaveAttribute(
      'href',
      '/releases/101',
    );
  });

  it('keeps its search, filters and order in the address', async () => {
    const user = userEvent.setup();
    const queries = asked();
    renderApp('/releases?source=nothing&from=words');
    await table();
    expect(queries.at(-1)?.toString()).toBe('sort=name&limit=50');

    await user.type(screen.getByRole('searchbox', { name: 'Search releases' }), 'low');
    await waitFor(() => {
      expect(queries.at(-1)?.get('q')).toBe('low');
    });
    await choose(user, 'Type', 'Albums');
    await choose(user, 'Source', 'Discogs');
    await choose(user, 'Saved', 'Saved albums');
    await choose(user, 'Order', 'Recently added');
    await user.type(screen.getByRole('textbox', { name: 'From year' }), '2020');
    await user.type(screen.getByRole('textbox', { name: 'To year' }), '2026');

    await waitFor(() => {
      expect(Object.fromEntries(queries.at(-1) ?? [])).toEqual({
        q: 'low',
        type: 'album',
        source: 'discogs',
        saved: 'true',
        sort: 'added',
        year_from: '2020',
        year_to: '2026',
        limit: '50',
      });
    });
    const list = await table();
    await waitFor(() => {
      expect(rows(list)).toHaveLength(1);
    });
    expect(within(list).getByRole('columnheader', { name: /Added/ })).toBeInTheDocument();
    expect(screen.getByText('1 shown')).toBeInTheDocument();

    await choose(user, 'Saved', 'Saved before');
    expect(await screen.findByText('No releases match')).toBeInTheDocument();
    expect(queries.at(-1)?.get('saved_before')).toBe('true');
    await user.clear(screen.getByRole('textbox', { name: 'From year' }));
    await waitFor(() => {
      expect(queries.at(-1)?.has('year_from')).toBe(false);
    });
  });
});
