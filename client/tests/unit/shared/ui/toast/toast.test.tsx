import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { useToast } from '@/shared/ui/toast/use-toast';
import type { ToastMessage } from '@/shared/ui/toast/use-toast';
import { UiProvider } from '@/shared/ui/ui-provider/ui-provider';

function Sender({ message }: { readonly message: ToastMessage }): ReactNode {
  const showToast = useToast();
  return (
    <button
      type="button"
      onClick={() => {
        showToast(message);
      }}
    >
      Send
    </button>
  );
}

async function send(message: ToastMessage): Promise<void> {
  render(
    <UiProvider>
      <Sender message={message} />
    </UiProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'Send' }));
}

describe('useToast', () => {
  it('shows a message with an action until it is dismissed', async () => {
    const onSelect = vi.fn();
    await send({ title: 'Deleted', action: { label: 'Undo', onSelect } });

    expect(await screen.findByText('Deleted')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(onSelect).toHaveBeenCalledOnce();

    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    await waitFor(() => {
      expect(screen.queryByText('Deleted')).not.toBeInTheDocument();
    });
  });

  it('announces a failure at once', async () => {
    await send({ title: 'Could not save', description: 'Reload the day.', danger: true });

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save');
  });
});
