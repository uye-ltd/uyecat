import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TextField } from '@/shared/ui/text-field/text-field';

describe('TextField', () => {
  it('names the input and describes it with the hint and the error', () => {
    render(<TextField label="Slug" hint="Part of the address" error="Taken" />);

    const input = screen.getByRole('textbox', { name: 'Slug' });
    expect(input).toBeInvalid();
    expect(input).toHaveAccessibleDescription('Part of the address Taken');
  });

  it('keeps the name when the label is hidden', () => {
    render(<TextField label="Search" hideLabel disabled />);

    expect(screen.getByRole('textbox', { name: 'Search' })).toBeDisabled();
  });
});
