import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Spinner } from '@/shared/ui/spinner/spinner';

describe('Spinner', () => {
  it('announces its label', () => {
    render(<Spinner label="Loading programmes" />);

    expect(screen.getByRole('status')).toHaveTextContent('Loading programmes');
  });
});
