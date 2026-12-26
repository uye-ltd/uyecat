import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ErrorState } from '@/shared/ui/error-state/error-state';

describe('ErrorState', () => {
  it('shows the title and message without a retry button', () => {
    render(<ErrorState title="Failed" message="Server unavailable" />);

    expect(screen.getByRole('alert')).toHaveTextContent('FailedServer unavailable');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('offers a retry', async () => {
    const onRetry = vi.fn();
    render(<ErrorState title="Failed" onRetry={onRetry} />);

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(onRetry).toHaveBeenCalledOnce();
  });
});
