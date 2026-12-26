import { useState } from 'react';
import type { ReactNode } from 'react';

import styles from './cover.module.css';

const PIXELS = { sm: 40, lg: 160 } as const;

/**
 * The cover of a release or playlist in a box of a fixed size, so that the page does not jump.
 * Without a picture, or when it does not load, the box says so.
 */
export function Cover({
  src,
  of,
  size = 'sm',
}: {
  readonly src: string | null;
  /** The title, for those who cannot see the picture. */
  readonly of: string;
  readonly size?: keyof typeof PIXELS | undefined;
}): ReactNode {
  const [failed, setFailed] = useState<string | null>(null);
  if (src === null || src === '' || failed === src) {
    return (
      <span className={styles.none} data-size={size} role="img" aria-label={`No cover of ${of}`} />
    );
  }
  return (
    <img
      className={styles.cover}
      data-size={size}
      src={src}
      alt={`Cover of ${of}`}
      width={PIXELS[size]}
      height={PIXELS[size]}
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
      onError={() => {
        setFailed(src);
      }}
    />
  );
}
