import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';

import { positionAt, usePlayer } from '@/entities/playback';
import type { PlayerState } from '@/entities/playback';
import { formatLength } from '@/shared/lib/time';

import styles from './player-bar.module.css';

const TICK_MS = 500;

/** The time that passes while something plays; the SDK reports changes only. */
function useNow(running: boolean): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (!running) {
      return undefined;
    }
    const timer = setInterval(() => {
      setNow(Date.now());
    }, TICK_MS);
    return () => {
      clearInterval(timer);
    };
  }, [running]);
  return now;
}

const clock = (seconds: number) => formatLength(Math.floor(seconds) * 1000);

/** Where the track is; a new place is asked for once, when the drag or the key is let go. */
export function SeekBar({ state }: { readonly state: PlayerState }): ReactNode {
  const player = usePlayer();
  const now = useNow(state.status === 'playing');
  const [draft, setDraft] = useState<number | null>(null);
  const position = draft ?? positionAt(state, Math.max(now, state.at));
  const commit = () => {
    if (draft !== null) {
      player.seek(draft);
      setDraft(null);
    }
  };
  return (
    <div className={styles.seek}>
      <span className={styles.time}>{clock(position)}</span>
      <input
        type="range"
        className={styles.range}
        aria-label="Position"
        aria-valuetext={`${clock(position)} of ${clock(state.duration)}`}
        min={0}
        max={Math.floor(state.duration)}
        step={1}
        value={Math.floor(position)}
        disabled={state.duration === 0}
        onChange={(event) => {
          setDraft(Number(event.currentTarget.value));
        }}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
      />
      <span className={styles.time}>{clock(state.duration)}</span>
    </div>
  );
}
