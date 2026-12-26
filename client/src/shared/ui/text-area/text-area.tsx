import { Field as BaseField } from '@base-ui/react/field';
import type { ComponentProps, ReactNode } from 'react';

import { Field } from '../field';
import type { FieldProps } from '../field';

import controls from '../field/field.module.css';
import styles from './text-area.module.css';

export interface TextAreaProps
  extends FieldProps, Omit<ComponentProps<'textarea'>, 'className' | 'disabled'> {}

/** Several lines of text. */
export function TextArea({
  label,
  hideLabel,
  hint,
  error,
  disabled,
  rows = 4,
  ...props
}: TextAreaProps): ReactNode {
  return (
    <Field label={label} hideLabel={hideLabel} hint={hint} error={error} disabled={disabled}>
      <BaseField.Control
        render={<textarea {...props} rows={rows} />}
        className={`${controls.control} ${styles.area}`}
      />
    </Field>
  );
}
