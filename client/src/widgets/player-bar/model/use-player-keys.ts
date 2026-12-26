import { useEffect } from 'react';

import { positionAt } from '@/entities/playback';
import type { Player } from '@/entities/playback';

const SEEK_SECONDS = 10;

/** Whether nothing has the focus but the page itself: no field, button, list or dialog. */
const onPage = (target: EventTarget | null): boolean =>
  target === document.body || (target instanceof HTMLElement && target.id === 'content');

function actionOf(player: Player, event: KeyboardEvent): (() => void) | null {
  const state = player.getState();
  const { status } = state;
  if (status !== 'playing' && status !== 'paused') {
    return null;
  }
  if (event.key === ' ') {
    return event.repeat
      ? null
      : () => {
          player.toggle();
        };
  }
  const step = { ArrowLeft: -SEEK_SECONDS, ArrowRight: SEEK_SECONDS }[event.key];
  return step === undefined
    ? null
    : () => {
        player.seek(Math.max(0, positionAt(player.getState(), Date.now()) + step));
      };
}

const isTaken = (event: KeyboardEvent): boolean =>
  event.defaultPrevented ||
  event.ctrlKey ||
  event.metaKey ||
  event.altKey ||
  event.shiftKey ||
  !onPage(event.target) ||
  // The match review has keys of its own and is worked through without looking away.
  window.location.pathname === '/matches';

/** Space pauses and goes on, the left and right arrows seek, while the page has the focus. */
export function usePlayerKeys(player: Player): void {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (isTaken(event)) {
        return;
      }
      const action = actionOf(player, event);
      if (action !== null) {
        event.preventDefault();
        action();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [player]);
}
