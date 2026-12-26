import { useEffect, useRef } from 'react';

// Where a letter is text, or a dialog asks something first.
const BUSY = 'input, textarea, select, [role="combobox"], [role="dialog"], [role="alertdialog"]';

const isElsewhere = (target: EventTarget | null) =>
  target instanceof HTMLElement && (target.isContentEditable || target.closest(BUSY) !== null);

/** Runs the action of a letter pressed alone, unless a field has the focus. */
export function useKeys(actions: Readonly<Record<string, () => void>>): void {
  const latest = useRef(actions);
  useEffect(() => {
    latest.current = actions;
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const { key, repeat, ctrlKey, metaKey, altKey, target } = event;
      // A held key must not decide pair after pair.
      if (repeat || ctrlKey || metaKey || altKey || isElsewhere(target)) {
        return;
      }
      const action = latest.current[key.toLowerCase()];
      if (action !== undefined) {
        event.preventDefault();
        action();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, []);
}
