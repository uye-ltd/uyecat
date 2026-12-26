import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { Tabs } from '@/shared/ui/tabs/tabs';

describe('Tabs', () => {
  it('opens the first view and switches to another', async () => {
    render(
      <Tabs
        label="Rules"
        items={[
          { value: 'week', label: 'Week', content: 'Every week' },
          { value: 'dates', label: 'Dates', content: 'One day' },
        ]}
      />,
    );
    expect(screen.getByRole('tabpanel', { name: 'Week' })).toHaveTextContent('Every week');

    await userEvent.click(screen.getByRole('tab', { name: 'Dates' }));

    expect(screen.getByRole('tabpanel', { name: 'Dates' })).toHaveTextContent('One day');
  });
});
