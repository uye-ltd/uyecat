import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import { problem } from '@/shared/mocks/problem';
import { mockDependencies, renderApp, server, TEST_API } from '@tests/support';

const API = `${TEST_API}/api/v1`;

const marks = () => screen.findByRole('region', { name: 'Your marks' });

async function open(path = '/artists/1') {
  const user = userEvent.setup();
  renderApp(path);
  const panel = await marks();
  await within(panel).findByRole('button', { name: 'Favourite' });
  return { user, region: panel };
}

afterEach(() => {
  sessionStorage.clear();
});

describe('what the user says of an entry', () => {
  it('toggles a favourite', async () => {
    const { user, region } = await open();
    const panel = within(region);
    const favourite = panel.getByRole('button', { name: 'Favourite' });
    expect(favourite).toHaveAttribute('aria-pressed', 'false');

    await user.click(favourite);
    await waitFor(() => {
      expect(favourite).toHaveAttribute('aria-pressed', 'true');
    });
  });

  it('adds a tag and takes it away', async () => {
    const { user, region } = await open('/labels/1');
    const panel = within(region);
    await user.type(panel.getByRole('combobox', { name: 'Add a tag' }), 'dub{Enter}');

    const tags = await panel.findByRole('list', { name: 'Tags' });
    expect(tags).toHaveTextContent('dub');
    expect(panel.getByRole('combobox', { name: 'Add a tag' })).toHaveValue('');
    await user.click(panel.getByRole('button', { name: 'Remove tag dub' }));
    await waitFor(() => {
      expect(panel.queryByRole('list', { name: 'Tags' })).not.toBeInTheDocument();
    });
  });

  it('saves a note only when asked, and keeps an unsaved one', async () => {
    const { user, region } = await open('/releases/101');
    const panel = within(region);
    const note = panel.getByRole('textbox', { name: 'Note' });
    const save = panel.getByRole('button', { name: 'Save note' });
    expect(save).toBeDisabled();

    await user.type(note, 'side B');
    expect(panel.getByText('Not saved yet')).toBeInTheDocument();
    expect(sessionStorage.getItem('note-draft:group:101')).toBe('side B');

    await user.click(save);
    expect(await panel.findByText(/^Saved /)).toBeInTheDocument();
    expect(sessionStorage.getItem('note-draft:group:101')).toBeNull();
  });

  it('brings back a note that was left unsaved, to save or discard', async () => {
    sessionStorage.setItem('note-draft:track:1', 'half a thought');
    const { user, region } = await open('/tracks/1');
    const panel = within(region);
    expect(panel.getByRole('textbox', { name: 'Note' })).toHaveValue('half a thought');

    await user.click(panel.getByRole('button', { name: 'Discard changes' }));
    expect(panel.getByRole('textbox', { name: 'Note' })).toHaveValue('');
  });

  it('hides after explaining, and shows again', async () => {
    const { user, region } = await open();
    const panel = within(region);
    await user.click(panel.getByRole('button', { name: 'Hide and don’t scan' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Hide this artist?' });
    expect(dialog).toHaveTextContent('scans stop collecting it');

    await user.click(within(dialog).getByRole('button', { name: 'Hide' }));
    expect(
      await panel.findByText('Hidden from lists and search; scans pass over it.'),
    ).toBeInTheDocument();
    await user.click(panel.getByRole('button', { name: 'Show again' }));
    expect(await panel.findByRole('button', { name: 'Hide and don’t scan' })).toBeInTheDocument();
  });

  it('keeps what was typed when saving fails', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    server.use(http.patch(`${API}/curation/:kind/:id`, () => problem(500, 'error', 'broken')));
    renderApp('/artists/1', dependencies);
    const panel = within(await marks());
    const note = await panel.findByRole('textbox', { name: 'Note' });

    await user.type(note, 'keep me');
    await user.click(panel.getByRole('button', { name: 'Save note' }));
    expect(await panel.findByRole('alert')).toBeInTheDocument();
    expect(note).toHaveValue('keep me');
  });

  it('words hiding a track for what has no scan, and offers to undo it', async () => {
    const { user, region } = await open('/tracks/1');
    const panel = within(region);
    await user.click(panel.getByRole('button', { name: 'Hide' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Hide this track?' });
    expect(dialog).not.toHaveTextContent('scans');

    await user.click(within(dialog).getByRole('button', { name: 'Hide' }));
    expect(await panel.findByText('Hidden from lists and search.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await panel.findByRole('button', { name: 'Hide' })).toBeInTheDocument();
  });

  it('says why a mark or a tag was not saved', async () => {
    const user = userEvent.setup();
    const dependencies = mockDependencies();
    const broken = () => problem(500, 'error', 'broken');
    server.use(
      http.patch(`${API}/curation/:kind/:id`, broken),
      http.post(`${API}/curation/:kind/:id/tags`, broken),
    );
    renderApp('/artists/1', dependencies);
    const panel = within(await marks());

    await user.click(await panel.findByRole('button', { name: 'Favourite' }));
    expect(await screen.findAllByText('Not saved')).not.toHaveLength(0);
    await user.type(panel.getByRole('combobox', { name: 'Add a tag' }), 'dub{Enter}');
    expect(await panel.findByRole('alert')).toBeInTheDocument();
  });
});
