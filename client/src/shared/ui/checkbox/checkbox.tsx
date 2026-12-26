import { Checkbox as BaseCheckbox } from '@base-ui/react/checkbox';
import type { ReactNode } from 'react';

import { Icon } from '../icon';

import styles from './checkbox.module.css';

export interface CheckboxProps {
  readonly label: ReactNode;
  readonly checked: boolean;
  readonly onCheckedChange: (checked: boolean) => void;
  readonly disabled?: boolean | undefined;
}

/** Choice that belongs to a form or a set, such as days of the week. */
export function Checkbox({
  label,
  checked,
  onCheckedChange,
  disabled = false,
}: CheckboxProps): ReactNode {
  return (
    <label className={styles.label}>
      <BaseCheckbox.Root
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
        className={styles.box}
      >
        <BaseCheckbox.Indicator className={styles.indicator}>
          <Icon name="check" />
        </BaseCheckbox.Indicator>
      </BaseCheckbox.Root>
      {label}
    </label>
  );
}
