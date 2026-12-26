import type { ReactNode } from 'react';

import type { Prefill } from '@/entities/collection';
import { AppLink } from '@/shared/lib/navigation';

/** The way to a job filled in as given; it is previewed there and started by the user. */
export function LoadLink({
  prefill,
  label,
  className,
  children,
}: {
  readonly prefill: Prefill;
  /** Names the link where its text does not. */
  readonly label?: string | undefined;
  readonly className?: string | undefined;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <AppLink to="/jobs/new" search={prefill} aria-label={label} className={className}>
      {children}
    </AppLink>
  );
}
