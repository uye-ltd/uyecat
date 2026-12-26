import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ConfirmDialog } from '@/shared/ui/confirm-dialog/confirm-dialog';

describe('ConfirmDialog', () => {
  it('confirms and cancels', async () => {
    const onConfirm = vi.fn();
    const onOpenChange = vi.fn();
    const props = {
      open: true,
      onOpenChange,
      title: 'Delete the episode?',
      description: 'Its tracklist will be lost.',
      confirmLabel: 'Delete',
      onConfirm,
    };
    const { rerender } = render(<ConfirmDialog {...props} danger />);
    expect(screen.getByRole('alertdialog', { name: 'Delete the episode?' })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(onOpenChange).not.toHaveBeenCalled();

    rerender(<ConfirmDialog {...props} pending />);
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onOpenChange.mock.lastCall?.[0]).toBe(false);
  });
});
