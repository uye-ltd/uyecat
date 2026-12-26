import { Fieldset } from '@base-ui/react/fieldset';
import { Radio } from '@base-ui/react/radio';
import { RadioGroup as BaseRadioGroup } from '@base-ui/react/radio-group';
import type { ReactNode } from 'react';

import { VisuallyHidden } from '../visually-hidden';

import styles from './radio-group.module.css';

export interface RadioGroupProps<Value extends string> {
  /** Names the group. */
  readonly label: string;
  /** Keeps the label for assistive technology only, where the row around names the group. */
  readonly hideLabel?: boolean | undefined;
  readonly options: readonly { readonly value: Value; readonly label: string }[];
  readonly value: Value;
  readonly onValueChange: (value: Value) => void;
}

/** One choice of a few that are all in sight, such as how often a job repeats. */
export function RadioGroup<Value extends string>({
  label,
  hideLabel = false,
  options,
  value,
  onValueChange,
}: RadioGroupProps<Value>): ReactNode {
  return (
    <Fieldset.Root
      className={styles.group}
      render={
        <BaseRadioGroup
          value={value}
          onValueChange={(next) => {
            onValueChange(next);
          }}
        />
      }
    >
      <Fieldset.Legend className={styles.legend}>
        {hideLabel ? <VisuallyHidden>{label}</VisuallyHidden> : label}
      </Fieldset.Legend>
      {options.map((option) => (
        <label key={option.value} className={styles.option}>
          <Radio.Root value={option.value} className={styles.radio}>
            <Radio.Indicator className={styles.indicator} />
          </Radio.Root>
          {option.label}
        </label>
      ))}
    </Fieldset.Root>
  );
}
