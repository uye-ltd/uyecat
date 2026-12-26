import type { ReactNode } from 'react';

import { Button, Icon } from '@/shared/ui';
import type { ButtonProps } from '@/shared/ui';

import type { PlayRequest } from '../model/player';
import { usePlayer } from '../model/player-context';

/** Key that plays; with `children` it says what, without them it is an icon named by `label`. */
export function PlayButton({
  request,
  label,
  children,
  size = 'sm',
}: {
  readonly request: PlayRequest;
  /** Names the key, such as "Play Untrue". */
  readonly label: string;
  readonly children?: ReactNode;
  readonly size?: ButtonProps['size'];
}): ReactNode {
  const player = usePlayer();
  return (
    <Button
      size={size}
      square={children === undefined}
      aria-label={children === undefined ? label : undefined}
      onClick={() => {
        player.play(request);
      }}
    >
      <Icon name="play" />
      {children}
    </Button>
  );
}
