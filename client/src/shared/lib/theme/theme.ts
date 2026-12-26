import { useState } from 'react';

export type Theme = 'light' | 'dark';

const KEY = 'uyecat.theme';

// Storage can be refused, as in some private windows: the theme then lasts until a reload.
function storedTheme(): Theme | undefined {
  try {
    const value = localStorage.getItem(KEY);
    return value === 'light' || value === 'dark' ? value : undefined;
  } catch {
    return undefined;
  }
}

function systemTheme(): Theme {
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

/** Applies the theme chosen earlier, before the first render; without one the system decides. */
export function applyStoredTheme(): void {
  const theme = storedTheme();
  if (theme !== undefined) {
    document.documentElement.dataset['theme'] = theme;
  }
}

/** The theme on screen and the switch to the other one, which is remembered. */
export function useTheme(): { readonly theme: Theme; readonly toggle: () => void } {
  const [theme, setTheme] = useState(() => storedTheme() ?? systemTheme());
  return {
    theme,
    toggle: () => {
      const next = theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset['theme'] = next;
      try {
        localStorage.setItem(KEY, next);
      } catch {
        // See `storedTheme`.
      }
      setTheme(next);
    },
  };
}
