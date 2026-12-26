import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Cover } from '@/shared/ui';

describe('Cover', () => {
  it('is lazy, of a fixed size, and says so when the picture does not load', () => {
    render(<Cover src="data:image/png;base64,AA==" of="Low Tide" />);
    const picture = screen.getByRole('img', { name: 'Cover of Low Tide' });
    expect(picture).toHaveAttribute('loading', 'lazy');
    expect(picture).toHaveAttribute('width', '40');

    fireEvent.error(picture);
    expect(screen.getByRole('img', { name: 'No cover of Low Tide' })).toBeInTheDocument();
  });
});
