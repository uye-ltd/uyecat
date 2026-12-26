import { createContext, use } from 'react';
import type { ReactNode } from 'react';

export interface AppLinkProps {
  /** A path of this application. */
  readonly to: string;
  readonly search?: object | undefined;
  readonly className?: string | undefined;
  readonly 'aria-label'?: string | undefined;
  readonly children: ReactNode;
}

type RenderLink = (props: AppLinkProps) => ReactNode;

const plainLink: RenderLink = ({ to, className, 'aria-label': label, children }) => (
  <a href={to} className={className} aria-label={label}>
    {children}
  </a>
);

const LinkContext = createContext<RenderLink>(plainLink);

/** Gives the layers below the application the link of its router. */
export const LinkProvider = LinkContext.Provider;

export function AppLink(props: AppLinkProps): ReactNode {
  return use(LinkContext)(props);
}
