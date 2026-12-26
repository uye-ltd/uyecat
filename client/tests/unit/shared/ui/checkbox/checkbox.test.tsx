import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Checkbox } from '@/shared/ui/checkbox/checkbox';

describe('Checkbox', () => {
  it('toggles from its label', async () => {
    const onCheckedChange = vi.fn();
    render(<Checkbox label="Monday" checked={false} onCheckedChange={onCheckedChange} />);

    await userEvent.click(screen.getByText('Monday'));

    expect(onCheckedChange.mock.lastCall?.[0]).toBe(true);
    expect(screen.getByRole('checkbox', { name: 'Monday' })).not.toBeChecked();
  });
});
