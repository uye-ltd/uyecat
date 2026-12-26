import { screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createStatistics } from '@/shared/mocks/collection-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

describe('the statistics', () => {
  it('count the entries, the records and the size, and mark estimates', async () => {
    renderApp('/statistics');

    const entries = within(await screen.findByRole('table', { name: 'Entries of the catalog' }));
    expect(entries.getByRole('row', { name: 'Releases 41,906 160 1,204' })).toBeInTheDocument();
    expect(entries.getByRole('row', { name: 'Tracks 291,830 – –' })).toBeInTheDocument();
    const records = within(screen.getByRole('table', { name: 'Records by kind and source' }));
    expect(records.getByRole('row', { name: 'Artists 9,800 4,100 350' })).toBeInTheDocument();
    const parts = within(screen.getByRole('table', { name: 'Size by part' }));
    expect(parts.getByRole('row', { name: /spotify ≈ 2,400,000/ })).toBeInTheDocument();
  });

  it('say when the catalog has no records', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.get(`${TEST_API}/api/v1/statistics`, () =>
        HttpResponse.json({ ...createStatistics(), records: {}, added: {} }),
      ),
    );

    renderApp('/statistics', dependencies);

    expect(await screen.findByText('The catalog has no records yet.')).toBeInTheDocument();
  });
});
