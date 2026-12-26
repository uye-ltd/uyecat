import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@tests/support';

describe('everything the user has marked', () => {
  it('leads from a mark to the list filtered by it', async () => {
    const user = userEvent.setup();
    renderApp('/artists/1');
    const panel = within(await screen.findByRole('region', { name: 'Your marks' }));
    await user.click(await panel.findByRole('button', { name: 'Favourite' }));
    await user.type(panel.getByRole('combobox', { name: 'Add a tag' }), 'dub{Enter}');
    await panel.findByRole('list', { name: 'Tags' });

    const main = screen.getByRole('navigation', { name: 'Main' });
    await user.click(within(main).getByRole('link', { name: 'Tags and favourites' }));
    expect(await screen.findByRole('link', { name: '1 artist tagged dub' })).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: '1 artist marked favourite' }));

    const table = await screen.findByRole('region', { name: 'Artists' });
    expect(within(table).getAllByRole('row')).toHaveLength(2);
    expect(table).toHaveTextContent('Favourite');
    expect(table).toHaveTextContent('dub');
    expect(screen.getByRole('combobox', { name: 'Show' })).toHaveTextContent('Favourites');
    expect(screen.getByRole('combobox', { name: 'Tag' })).toHaveTextContent('Any tag');
  });

  it('says so when nothing is marked', async () => {
    renderApp('/marked');
    expect(await screen.findByText(/No tags yet/)).toBeInTheDocument();
    expect(screen.getAllByText('None')).toHaveLength(2);
    renderApp('/releases');
    expect(await screen.findByRole('combobox', { name: 'Show' })).toHaveTextContent(
      'All but hidden',
    );
  });

  it('filters the tracks and releases by the address', async () => {
    renderApp('/tracks?hidden=true');
    expect(await screen.findByText('No tracks match')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Show' })).toHaveTextContent('Hidden only');
  });

  it('narrows a list to favourites, hidden entries and a tag', async () => {
    const user = userEvent.setup();
    renderApp('/releases');
    const choose = async (name: string, option: string) => {
      await user.click(await screen.findByRole('combobox', { name }));
      await user.click(await screen.findByRole('option', { name: option }));
    };

    await choose('Show', 'Favourites');
    expect(await screen.findByText('No releases match')).toBeInTheDocument();
    await choose('Show', 'Hidden only');
    await choose('Show', 'All but hidden');
    expect(await screen.findByRole('region', { name: 'Releases' })).toBeInTheDocument();
  });

  it('keeps the tag of the address selectable', async () => {
    const user = userEvent.setup();
    renderApp('/artists?tag=gone&hidden=true');
    const tag = await screen.findByRole('combobox', { name: 'Tag' });
    expect(tag).toHaveTextContent('gone');

    await user.click(tag);
    await user.click(await screen.findByRole('option', { name: 'Any tag' }));
    expect(await screen.findByRole('combobox', { name: 'Show' })).toHaveTextContent('Hidden only');
  });
});
