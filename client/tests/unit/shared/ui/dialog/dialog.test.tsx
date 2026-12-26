import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Dialog } from '@/shared/ui/dialog/dialog';

describe('Dialog', () => {
  it('is named and described, and closes from its key', async () => {
    const onOpenChange = vi.fn();
    render(
      <Dialog
        open
        onOpenChange={onOpenChange}
        title="New programme"
        description="Its length stays."
        actions={<button type="button">Create</button>}
      >
        Fields
      </Dialog>,
    );

    const dialog = screen.getByRole('dialog', { name: 'New programme' });
    expect(dialog).toHaveAccessibleDescription('Its length stays.');
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));

    expect(onOpenChange.mock.lastCall?.[0]).toBe(false);
  });

  it('may hold a title only', () => {
    render(<Dialog open onOpenChange={vi.fn()} title="Nothing else" />);

    expect(screen.getByRole('dialog')).toHaveTextContent(/^Nothing else$/);
  });
});
