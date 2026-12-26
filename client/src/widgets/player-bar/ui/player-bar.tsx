import { useEffect } from 'react';
import type { ReactNode } from 'react';

import { spotifyPage, usePlayer, usePlayerState } from '@/entities/playback';
import type { PlayerState, PlayRequest } from '@/entities/playback';
import { AppLink } from '@/shared/lib/navigation';
import { Button, Cover, Icon, VisuallyHidden } from '@/shared/ui';

import { usePlayerKeys } from '../model/use-player-keys';

import { SeekBar } from './seek-bar';

import styles from './player-bar.module.css';

function Track({ state }: { readonly state: PlayerState }): ReactNode {
  const { track, status } = state;
  if (track === null) {
    return (
      <p className={styles.track}>{status === 'starting' ? 'Starting…' : 'Nothing is playing'}</p>
    );
  }
  return (
    <div className={styles.now}>
      <Cover src={track.cover} of={track.title} />
      <p className={styles.track}>
        <AppLink to={track.page} className={styles.title}>
          {track.title}
        </AppLink>
        <span className={styles.artists}>{track.artists}</span>
      </p>
    </div>
  );
}

function Transport({ state }: { readonly state: PlayerState }): ReactNode {
  const player = usePlayer();
  const playing = state.status === 'playing' || state.status === 'starting';
  const still = state.status !== 'playing' && state.status !== 'paused';
  return (
    <div className={styles.transport}>
      <Button
        square
        aria-label="Previous track"
        disabled={still}
        onClick={() => {
          player.previous();
        }}
      >
        <Icon name="previous" />
      </Button>
      <Button
        square
        aria-label={playing ? 'Pause' : 'Play'}
        onClick={() => {
          player.toggle();
        }}
      >
        <Icon name={playing ? 'pause' : 'play'} />
      </Button>
      <Button
        square
        aria-label="Next track"
        disabled={still}
        onClick={() => {
          player.next();
        }}
      >
        <Icon name="next" />
      </Button>
    </div>
  );
}

function Problem({
  state,
  request,
}: {
  readonly state: PlayerState;
  readonly request: PlayRequest;
}): ReactNode {
  const { problem } = state;
  if (problem === null) {
    return null;
  }
  return (
    <div role="alert" className={styles.problem}>
      <span>{problem.message}</span>
      {problem.settings && <AppLink to="/settings">Open Settings</AppLink>}
      <a href={spotifyPage(request)} target="_blank" rel="noreferrer">
        Open in Spotify
      </a>
    </div>
  );
}

function Volume({ volume }: { readonly volume: number }): ReactNode {
  const player = usePlayer();
  return (
    <input
      type="range"
      className={styles.volume}
      aria-label="Volume"
      min={0}
      max={100}
      step={5}
      value={Math.round(volume * 100)}
      onChange={(event) => {
        player.setVolume(Number(event.currentTarget.value) / 100);
      }}
    />
  );
}

/** The player at the foot of the frame, there once something has been asked to play. */
export function PlayerBar(): ReactNode {
  const player = usePlayer();
  const state = usePlayerState((current) => current);
  usePlayerKeys(player);
  // The frame goes when the session does; the music must not go on unseen.
  useEffect(
    () => () => {
      player.reset();
    },
    [player],
  );
  const { request, track } = state;
  return (
    <>
      {/* Said once for each track, not while its time runs. */}
      <VisuallyHidden>
        <span role="status">
          {track === null ? '' : `Playing ${track.title} by ${track.artists}`}
        </span>
      </VisuallyHidden>
      {request !== null && (
        <aside className={styles.bar} aria-label="Player" data-player>
          <Problem state={state} request={request} />
          <div className={styles.row}>
            <Track state={state} />
            <Transport state={state} />
            <SeekBar state={state} />
            <Volume volume={state.volume} />
            <Button
              square
              variant="quiet"
              aria-label="Close the player"
              onClick={() => {
                player.reset();
              }}
            >
              <Icon name="close" />
            </Button>
          </div>
        </aside>
      )}
    </>
  );
}
