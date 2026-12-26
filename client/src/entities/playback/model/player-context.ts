import { useSyncExternalStore } from 'react';

import { createRequiredContext } from '@/shared/lib/react';

import type { Player, PlayerState } from './player';

const { Provider, useValue } = createRequiredContext<Player>('PlayerContext');

/** Provides the one player of the application. */
export const PlayerProvider = Provider;

export const usePlayer = useValue;

/** Selects a part of the state; the component renders only when it changes. */
export function usePlayerState<T>(select: (state: PlayerState) => T): T {
  const player = usePlayer();
  return useSyncExternalStore(player.subscribe, () => select(player.getState()));
}
