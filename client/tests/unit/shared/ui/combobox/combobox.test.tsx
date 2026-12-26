import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Combobox } from '@/shared/ui/combobox/combobox';

const HEALER = { value: 'a1', label: 'DJ Healer', hint: '34 tracks' };

describe('Combobox', () => {
  it('searches as the text is typed and reports the choice', async () => {
    const onSearch = vi.fn();
    const onValueChange = vi.fn();
    render(
      <Combobox
        label="Artist"
        suggestions={[HEALER]}
        onSearch={onSearch}
        value={null}
        onValueChange={onValueChange}
      />,
    );

    await userEvent.type(screen.getByRole('combobox', { name: 'Artist' }), 'dj');
    expect(onSearch).toHaveBeenLastCalledWith('dj');
    onSearch.mockClear();
    await userEvent.click(await screen.findByRole('option', { name: /DJ Healer/ }));

    expect(onValueChange.mock.lastCall?.[0]).toEqual(HEALER);
    expect(onSearch).not.toHaveBeenCalled();
  });

  it('tells a running search from an empty result', async () => {
    const props = {
      label: 'Artist',
      suggestions: [],
      onSearch: vi.fn(),
      value: null,
      onValueChange: vi.fn(),
    };
    const { rerender } = render(<Combobox {...props} loading />);

    await userEvent.type(screen.getByRole('combobox'), 'x');
    expect(await screen.findByText('Searching')).toBeInTheDocument();
    expect(screen.queryByText('Nothing found')).not.toBeInTheDocument();

    rerender(<Combobox {...props} />);
    expect(screen.getByText('Nothing found')).toBeInTheDocument();
  });
});
