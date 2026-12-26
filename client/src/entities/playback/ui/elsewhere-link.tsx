import type { ReactNode } from 'react';

/** For what has no Spotify to play: the page of the other source, opened beside this one. */
export function ElsewhereLink({
  href,
  source,
  className,
}: {
  readonly href: string;
  readonly source: string;
  readonly className?: string | undefined;
}): ReactNode {
  return (
    <a href={href} target="_blank" rel="noreferrer" className={className}>
      Listen at {source}
    </a>
  );
}
