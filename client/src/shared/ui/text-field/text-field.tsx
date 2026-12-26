import { Field as BaseField } from '@base-ui/react/field';
import type { ComponentProps, ReactNode } from 'react';

import { Field } from '../field';
import type { ControlAppearance, FieldProps } from '../field';

import controls from '../field/field.module.css';

export interface TextFieldProps
  extends FieldProps, Omit<ComponentProps<typeof BaseField.Control>, 'className' | 'disabled'> {
  readonly appearance?: ControlAppearance | undefined;
}

/** One line of text. */
export function TextField({
  label,
  hideLabel,
  hint,
  error,
  disabled,
  type = 'text',
  appearance = 'box',
  ...props
}: TextFieldProps): ReactNode {
  return (
    <Field label={label} hideLabel={hideLabel} hint={hint} error={error} disabled={disabled}>
      <BaseField.Control
        {...props}
        type={type}
        data-appearance={appearance}
        className={controls.control}
      />
    </Field>
  );
}
