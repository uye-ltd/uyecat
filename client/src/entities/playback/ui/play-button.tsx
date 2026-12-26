import type { ReactNode } from 'react';

import { Button, Icon } from '@/shared/ui';
import type { ButtonProps } from '@/shared/ui';

import type { PlayRequest } from '../model/player';
import { usePlayer } from '../model/player-context';

/** Key that plays, named by `label`; without `children` it is an icon alone. */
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
      aria-label={label}
      onClick={() => {
        player.play(request);
      }}
    >
      <Icon name="play" />
      {children}
    </Button>
  );
}
