import { focusManager, useQuery } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { pollAfter } from '@/shared/api/poll';
import { createQueryWrapper } from '@tests/support';

const every = pollAfter((data: { seconds: number }) => data.seconds);

describe('pollAfter', () => {
  afterEach(() => {
    focusManager.setFocused(undefined);
    vi.useRealTimers();
  });

  it('follows the answer, with a fallback until there is one', () => {
    expect(every({ state: { data: { seconds: 2 } } })).toBe(2000);
    expect(every({ state: { data: undefined } })).toBe(30_000);
  });

  it('stops while the tab is hidden', async () => {
    vi.useFakeTimers();
    const queryFn = vi.fn(() => Promise.resolve({ seconds: 1 }));
    renderHook(() => useQuery({ queryKey: ['poll'], queryFn, refetchInterval: every }), {
      wrapper: createQueryWrapper(),
    });
    await act(() => vi.advanceTimersByTimeAsync(2500));
    const shown = queryFn.mock.calls.length;
    expect(shown).toBeGreaterThan(1);

    act(() => {
      focusManager.setFocused(false);
    });
    await act(() => vi.advanceTimersByTimeAsync(5000));

    expect(queryFn.mock.calls).toHaveLength(shown);
  });
});
