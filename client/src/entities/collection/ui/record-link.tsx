import type { ReactNode } from 'react';

import { AppLink } from '@/shared/lib/navigation';

interface Props {
  /** Null for what the catalog has no page of. */
  readonly id: number | null;
  readonly className?: string | undefined;
  readonly children: ReactNode;
}

function RecordLink({ to, id, className, children }: Props & { readonly to: string }): ReactNode {
  if (id === null) {
    return <span className={className}>{children}</span>;
  }
  return (
    <AppLink to={`${to}/${String(id)}`} className={className}>
      {children}
    </AppLink>
  );
}

/** The way to the page of a release. */
export function ReleaseLink(props: Props): ReactNode {
  return <RecordLink to="/releases" {...props} />;
}

/** The way to the page of a recording. */
export function TrackLink(props: Props): ReactNode {
  return <RecordLink to="/tracks" {...props} />;
}
