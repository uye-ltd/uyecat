import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createJobs } from '@/shared/mocks/jobs-data';
import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const FOLLOWED = 'All releases by the artists I follow';
const LABEL = 'All releases on the label Night Harbour Records';
const ARTIST = 'All releases by artist Paper Lanterns';

async function order(): Promise<(string | null)[]> {
  const panel = await screen.findByRole('region', { name: 'Unfinished' });
  return within(panel)
    .getAllByRole('listitem')
    .filter((item) => item.getAttribute('draggable') === 'true')
    .map((item) => item.getAttribute('aria-label'));
}

const job = async (title: string) =>
  within(await screen.findByRole('region', { name: 'Unfinished' })).findByRole('listitem', {
    name: title,
  });

describe('the queue', () => {
  it('is reordered with the keys and by dragging', async () => {
    const user = userEvent.setup();
    renderApp('/jobs');
    await job(ARTIST);

    await user.click(screen.getByRole('button', { name: `Move up: ${ARTIST}` }));
    await waitFor(async () => {
      expect(await order()).toEqual([LABEL, ARTIST, FOLLOWED]);
    });
    expect(screen.getByRole('button', { name: `Move up: ${ARTIST}` })).toHaveFocus();
    expect(screen.getByText(`${ARTIST} is now number 2 in the queue.`)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: `Move down: ${LABEL}` }));
    await waitFor(async () => {
      expect(await order()).toEqual([ARTIST, LABEL, FOLLOWED]);
    });
    // The ends of the queue stay where they are.
    await user.click(screen.getByRole('button', { name: `Move up: ${ARTIST}` }));
    await user.click(screen.getByRole('button', { name: `Move down: ${FOLLOWED}` }));

    const data = { setData: () => undefined };
    fireEvent.dragStart(await job(FOLLOWED), { dataTransfer: data });
    fireEvent.dragOver(await job(ARTIST));
    fireEvent.drop(await job(ARTIST));
    fireEvent.dragEnd(await job(FOLLOWED));
    await waitFor(async () => {
      expect(await order()).toEqual([FOLLOWED, ARTIST, LABEL]);
    });

    fireEvent.dragStart(await job(FOLLOWED), { dataTransfer: data });
    fireEvent.drop(await job(LABEL));
    await waitFor(async () => {
      expect(await order()).toEqual([ARTIST, LABEL, FOLLOWED]);
    });
  });

  it('pauses, continues and cancels', async () => {
    const user = userEvent.setup();
    renderApp('/jobs');
    await job(ARTIST);

    await user.click(screen.getByRole('button', { name: `Pause: ${ARTIST}` }));
    await waitFor(async () => {
      expect(await job(ARTIST)).toHaveTextContent('Paused');
    });
    await user.click(screen.getByRole('button', { name: `Continue: ${ARTIST}` }));
    await waitFor(async () => {
      expect(await job(ARTIST)).toHaveTextContent('Queued');
    });

    await user.click(screen.getByRole('button', { name: `Pause: ${LABEL}` }));
    await waitFor(async () => {
      expect(await job(LABEL)).toHaveTextContent('Pausing at the next safe point');
    });

    await user.click(screen.getByRole('button', { name: `Cancel: ${ARTIST}` }));
    await user.click(screen.getByRole('button', { name: 'Cancel the job' }));
    await waitFor(async () => {
      expect(await order()).toEqual([LABEL, FOLLOWED]);
    });
  });

  it('says that a job could not be changed', async () => {
    const dependencies = mockDependencies();
    server.use(
      http.post(`${API}/jobs/:id/pause`, () => problem(409, 'conflict', 'the job is over')),
    );
    const user = userEvent.setup();
    renderApp('/jobs', dependencies);
    await job(ARTIST);

    await user.click(screen.getByRole('button', { name: `Pause: ${ARTIST}` }));

    expect((await screen.findAllByText('the job is over')).length).toBeGreaterThan(0);
  });

  it('shows the repeats and stops one', async () => {
    const user = userEvent.setup();
    renderApp('/jobs');
    const repeats = await screen.findByRole('region', { name: 'Repeats' });
    expect(await within(repeats).findByRole('listitem', { name: FOLLOWED })).toHaveTextContent(
      'The next run is set when this one ends',
    );

    await user.click(within(repeats).getByRole('combobox', { name: `Repeat: ${FOLLOWED}` }));
    await user.click(await screen.findByRole('option', { name: 'Never' }));

    expect(await within(repeats).findByText('No job repeats.')).toBeVisible();
  });

  it('pages through what is over and runs a job again', async () => {
    const dependencies = mockDependencies();
    const over = createJobs().filter((found) => found.finished_at !== null);
    const offsets: string[] = [];
    server.use(
      http.get(`${API}/jobs/finished`, ({ request }) => {
        offsets.push(new URL(request.url).searchParams.get('offset') ?? '');
        return HttpResponse.json({ items: over, total: 41 });
      }),
    );
    const user = userEvent.setup();
    renderApp('/jobs', dependencies);
    const panel = await screen.findByRole('region', { name: 'Finished' });
    await within(panel).findByText('1 to 20 of 41');

    await user.click(within(panel).getByRole('button', { name: 'Older' }));
    await user.click(await within(panel).findByRole('button', { name: 'Older' }));
    await user.click(within(panel).getByRole('button', { name: 'Newer' }));

    expect(await within(panel).findByText('21 to 40 of 41')).toBeVisible();
    expect(offsets).toEqual(expect.arrayContaining(['0', '20', '40']));

    await user.click(
      within(panel).getByRole('button', {
        name: 'Run again: All releases by artist Glass Orchard',
      }),
    );
    expect(
      await screen.findByRole('heading', { name: 'All releases by artist Glass Orchard' }),
    ).toBeVisible();
    expect(screen.getByRole('main')).toHaveFocus();
  });

  it('is empty before the first job', async () => {
    const dependencies = mockDependencies();
    const nothing = () => HttpResponse.json({ items: [], total: 0 });
    server.use(
      http.get(`${API}/jobs`, nothing),
      http.get(`${API}/jobs/finished`, nothing),
      http.get(`${API}/jobs/repeats`, nothing),
    );

    renderApp('/jobs', dependencies);

    expect(await screen.findByText(/Nothing is queued/)).toBeVisible();
    expect(await screen.findByText('No job is over yet.')).toBeVisible();
    expect(await screen.findByText('No job repeats.')).toBeVisible();
  });

  it('offers to try again when the server cannot be reached', async () => {
    const dependencies = mockDependencies();
    server.use(http.get(`${API}/jobs`, () => HttpResponse.error()));

    renderApp('/jobs', dependencies);

    expect(await screen.findByText('Could not load the queue')).toBeVisible();
  });
});
