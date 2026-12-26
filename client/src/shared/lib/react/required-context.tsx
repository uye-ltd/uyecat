import { createContext, use } from 'react';
import type { ReactNode } from 'react';

/**
 * Creates a context whose hook throws when no provider is mounted, so missing wiring fails loudly
 * instead of falling back to a default value.
 */
export function createRequiredContext<T>(name: string): {
  Provider: (props: { value: T; children: ReactNode }) => ReactNode;
  useValue: () => T;
} {
  const Context = createContext<{ value: T } | null>(null);
  Context.displayName = name;

  function Provider({ value, children }: { value: T; children: ReactNode }): ReactNode {
    return <Context value={{ value }}>{children}</Context>;
  }

  function useValue(): T {
    const holder = use(Context);
    if (holder === null) {
      throw new Error(`${name} is missing; wrap the tree in its provider`);
    }
    return holder.value;
  }

  return { Provider, useValue };
}
