import type { ComponentProps, ReactNode } from 'react';

import type { ButtonVariant } from './button';

import styles from './button.module.css';

export interface ButtonLinkProps extends Omit<ComponentProps<'a'>, 'className'> {
  readonly href: string;
  readonly variant?: ButtonVariant | undefined;
}

/** Link drawn as a button; it loads a page of the server, not a route. */
export function ButtonLink({
  variant = 'secondary',
  children,
  ...props
}: ButtonLinkProps): ReactNode {
  return (
    <a {...props} data-variant={variant} className={styles.button}>
      {children}
    </a>
  );
}
