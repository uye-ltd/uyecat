import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';

/** The way to the page of a job. */
export function JobLink({
  id,
  label,
  children,
}: {
  readonly id: string;
  /** Names the link where its text does not. */
  readonly label?: string | undefined;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <Link to="/jobs/$jobId" params={{ jobId: id }} aria-label={label}>
      {children}
    </Link>
  );
}
