import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Select } from '@/shared/ui/select/select';

const OPTIONS = [
  { value: 1, label: 'Channel 1' },
  { value: 2, label: 'Channel 2' },
];

describe('Select', () => {
  it('names the control and reports the choice', async () => {
    const onValueChange = vi.fn();
    render(<Select label="Channel" options={OPTIONS} value={null} onValueChange={onValueChange} />);
    const trigger = screen.getByRole('combobox', { name: /Channel/ });
    expect(trigger).toHaveTextContent('Choose');

    await userEvent.click(trigger);
    await userEvent.click(await screen.findByRole('option', { name: 'Channel 2' }));

    expect(onValueChange).toHaveBeenCalledWith(2);
  });

  it('shows the label of the value', () => {
    render(<Select label="Channel" options={OPTIONS} value={1} onValueChange={vi.fn()} />);

    expect(screen.getByRole('combobox')).toHaveTextContent('Channel 1');
  });
});
