import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { applyStoredTheme, useTheme } from '@/shared/lib/theme/theme';

describe('theme', () => {
  afterEach(() => {
    localStorage.clear();
    delete document.documentElement.dataset['theme'];
  });

  it('leaves the choice to the system until one is made', () => {
    applyStoredTheme();

    expect(document.documentElement).not.toHaveAttribute('data-theme');
  });

  it('applies the stored choice', () => {
    localStorage.setItem('uyecat.theme', 'dark');

    applyStoredTheme();

    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    expect(renderHook(useTheme).result.current.theme).toBe('dark');
  });

  it('works when storage is refused', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('denied');
      },
      setItem: () => {
        throw new Error('denied');
      },
      clear: () => undefined,
    });
    applyStoredTheme();
    const { result } = renderHook(useTheme);

    act(() => {
      result.current.toggle();
    });

    expect(result.current.theme).toBe('dark');
  });
});
