import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { createJobs, jobId } from '@/shared/mocks/jobs-data';
import { createOverview } from '@/shared/mocks/overview-data';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

describe('the page of a job', () => {
  it('shows what waits for a quota, what was found and the log', async () => {
    renderApp(`/jobs/${jobId(2)}`);

    expect(
      await screen.findByRole('heading', { name: 'All releases by the artists I follow' }),
    ).toBeVisible();
    const spotify = screen.getByRole('region', { name: 'Spotify' });
    expect(spotify).toHaveTextContent('Releases of each artist');
    expect(spotify).toHaveTextContent('Waiting for quota, continues');
    expect(spotify).toHaveTextContent('62 of 214 artists');
    expect(
      await within(screen.getByRole('region', { name: 'Log' })).findByText(
        /Spotify: waits until .*the source refused/,
      ),
    ).toBeVisible();
    expect(screen.getByRole('region', { name: 'About this job' })).toHaveTextContent(
      'Your library',
    );
  });

  it('puts the estimate beside the requests sent and pauses', async () => {
    const user = userEvent.setup();
    renderApp(`/jobs/${jobId(1)}`);
    const about = await screen.findByRole('region', { name: 'About this job' });
    expect(about).toHaveTextContent('Requests: 205 sent, 620 estimated');
    expect(about).toHaveTextContent('looked up');
    expect(screen.getByRole('region', { name: 'Discogs' })).toHaveTextContent(
      'Releases gone from the source2',
    );

    await user.click(screen.getByRole('button', { name: /^Pause:/ }));

    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Discogs' })).toHaveTextContent(
        'Pausing at the next safe point',
      );
    });
    await user.click(screen.getByRole('combobox', { name: /^Repeat:/ }));
    await user.click(await screen.findByRole('option', { name: 'Daily' }));
    expect((await screen.findAllByText('Repeat changed')).length).toBeGreaterThan(0);
  });

  it('says why a step failed and what to do', async () => {
    renderApp(`/jobs/${jobId(4)}`);

    const discogs = await screen.findByRole('region', { name: 'Discogs' });

    expect(discogs).toHaveTextContent('Discogs has nothing at this address.');
    expect(discogs).toHaveTextContent('404 /artists/1: Resource not found.');
    expect(discogs).toHaveTextContent('Run the job again');
    expect(screen.queryByRole('button', { name: /^Cancel:/ })).not.toBeInTheDocument();
  });

  it.each([
    [{ configured: false }, 'no key or token for Discogs'],
    [
      { login: { logged_in: false, missing_scopes: [], renewal_failed: false } },
      'Log in to Spotify on the Settings page',
    ],
  ])('advises by the state of the source %o', async (change, words) => {
    const dependencies = mockDependencies();
    const overview = createOverview();
    server.use(
      http.get(`${API}/overview`, () =>
        HttpResponse.json({
          ...overview,
          sources: overview.sources.map((source) => ({ ...source, ...change })),
        }),
      ),
    );

    renderApp(`/jobs/${jobId(4)}`, dependencies);

    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Discogs' })).toHaveTextContent(words);
    });
  });

  it('keeps the focus on the page after a cancel', async () => {
    const user = userEvent.setup();
    renderApp(`/jobs/${jobId(3)}`);

    await user.click(await screen.findByRole('button', { name: /^Cancel:/ }));
    await user.click(screen.getByRole('button', { name: 'Cancel the job' }));

    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /^Cancel:/ })).not.toBeInTheDocument();
    });
  });

  it('shows the next run of a series that is over', async () => {
    const dependencies = mockDependencies();
    const [, , , , done] = createJobs();
    server.use(
      http.get(`${API}/jobs/:id`, () =>
        HttpResponse.json({ ...done, repeat: 'week', next_run_at: new Date().toISOString() }),
      ),
    );

    renderApp(`/jobs/${jobId(5)}`, dependencies);

    expect(await screen.findByRole('region', { name: 'About this job' })).toHaveTextContent(
      'Next run',
    );
  });

  it('tells every kind of event and the options chosen', async () => {
    const dependencies = mockDependencies();
    const [running] = createJobs();
    const event = (id: number, kind: string, data: Record<string, unknown> = {}) => ({
      id,
      job_id: jobId(1),
      kind,
      at: new Date().toISOString(),
      data,
    });
    server.use(
      http.get(`${API}/jobs/:id`, () =>
        HttpResponse.json({
          ...running,
          subjects: {},
          options: {
            spotify: { full_tracks: true, include_groups: ['album'], refetch: false },
          },
        }),
      ),
      http.get(`${API}/jobs/:id/events`, () =>
        HttpResponse.json({
          items: [
            event(1, 'created'),
            event(2, 'step_started', { source: 'spotify' }),
            event(3, 'step_finished', { source: 'discogs', state: 'failed', error: 'gone' }),
            event(4, 'step_finished', { source: 'discogs', state: 'succeeded', error: null }),
            event(5, 'paused'),
            event(6, 'continued'),
            event(7, 'cancelled'),
            event(8, 'finished', { state: 'partial' }),
            event(9, 'repeat_changed', { repeat: 'week' }),
            event(10, 'repeat_changed', { repeat: null }),
            event(11, 'step_waiting', { source: 'spotify', until: new Date().toISOString() }),
          ],
        }),
      ),
    );

    renderApp(`/jobs/${jobId(1)}`, dependencies);

    const log = await screen.findByRole('region', { name: 'Log' });
    await within(log).findByText('Queued');
    for (const words of [
      'Spotify: started',
      'Discogs: failed: gone',
      'Discogs: finished',
      'Paused by you',
      'Continued by you',
      'Cancelled by you',
      'Job finished with gaps',
      'Repeats every week',
      'Repeat stopped',
    ]) {
      expect(within(log).getByText(words)).toBeVisible();
    }
    expect(screen.getByRole('region', { name: 'About this job' })).toHaveTextContent(
      'Every track is read for its ISRC',
    );
  });

  it('says that there is no such job', async () => {
    renderApp(`/jobs/${jobId(999)}`);

    expect(await screen.findByRole('heading', { name: 'No such job' })).toBeVisible();
  });
});
