import { Field as BaseField } from '@base-ui/react/field';
import type { ReactNode } from 'react';

import { VisuallyHidden } from '../visually-hidden';

import styles from './field.module.css';

/** A boxed control, or a word of the large job sentence. */
export type ControlAppearance = 'box' | 'sentence';

/** Props shared by every labelled control. */
export interface FieldProps {
  readonly label: string;
  /** Keeps the label for assistive technology only. */
  readonly hideLabel?: boolean | undefined;
  readonly hint?: ReactNode;
  readonly error?: string | undefined;
  readonly disabled?: boolean | undefined;
}

/** Label, hint, and error around a control. */
export function Field({
  label,
  hideLabel = false,
  hint,
  error,
  disabled = false,
  nativeLabel = true,
  children,
}: FieldProps & {
  /** False when the control is a button, which a native label does not name. */
  readonly nativeLabel?: boolean | undefined;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <BaseField.Root invalid={error !== undefined} disabled={disabled} className={styles.root}>
      <BaseField.Label
        className={styles.label}
        nativeLabel={nativeLabel}
        {...(nativeLabel ? {} : { render: <div /> })}
      >
        {hideLabel ? <VisuallyHidden>{label}</VisuallyHidden> : label}
      </BaseField.Label>
      {children}
      {hint !== undefined && (
        <BaseField.Description className={styles.hint}>{hint}</BaseField.Description>
      )}
      {error !== undefined && (
        <BaseField.Error match className={styles.error}>
          {error}
        </BaseField.Error>
      )}
    </BaseField.Root>
  );
}
