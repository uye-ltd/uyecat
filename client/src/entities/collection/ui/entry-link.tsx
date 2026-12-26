import type { ReactNode } from 'react';

import { AppLink } from '@/shared/lib/navigation';

import type { EntryKind } from '../model/collection';

/** The way to the page of an artist or label; a credit that names nobody is only its name. */
export function EntryLink({
  kind,
  id,
  className,
  children,
}: {
  readonly kind: EntryKind;
  readonly id: number | null;
  readonly className?: string | undefined;
  readonly children: ReactNode;
}): ReactNode {
  if (id === null) {
    return <span className={className}>{children}</span>;
  }
  return (
    <AppLink to={`/${kind}s/${String(id)}`} className={className}>
      {children}
    </AppLink>
  );
}
