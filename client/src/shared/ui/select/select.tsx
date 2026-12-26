import { Select as BaseSelect } from '@base-ui/react/select';
import type { ReactNode } from 'react';

import { Field } from '../field';
import type { ControlAppearance, FieldProps } from '../field';
import { Icon } from '../icon';

import controls from '../field/field.module.css';
import lists from '../popup-list/popup-list.module.css';
import styles from './select.module.css';

/** One choice of a list. */
export interface Option<Value extends string | number = string> {
  readonly value: Value;
  readonly label: string;
}

interface ListProps<Value extends string | number> extends FieldProps {
  readonly options: readonly Option<Value>[];
  readonly placeholder?: string | undefined;
  readonly appearance?: ControlAppearance | undefined;
}

export interface SelectProps<Value extends string | number> extends ListProps<Value> {
  readonly value: Value | null;
  readonly onValueChange: (value: Value) => void;
}

export interface MultiSelectProps<Value extends string | number> extends ListProps<Value> {
  readonly value: readonly Value[];
  readonly onValueChange: (value: Value[]) => void;
}

function Trigger({
  appearance,
  children,
}: {
  readonly appearance: ControlAppearance;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <BaseSelect.Trigger
      data-appearance={appearance}
      className={`${controls.control} ${styles.trigger}`}
    >
      {children}
      <Icon name="chevron-down" />
    </BaseSelect.Trigger>
  );
}

function Popup<Value extends string | number>({
  options,
}: {
  readonly options: readonly Option<Value>[];
}): ReactNode {
  return (
    <BaseSelect.Portal>
      <BaseSelect.Positioner
        className={lists.positioner}
        sideOffset={4}
        alignItemWithTrigger={false}
      >
        <BaseSelect.Popup className={lists.popup}>
          <BaseSelect.List className={lists.list}>
            {options.map((option) => (
              <BaseSelect.Item key={option.value} value={option.value} className={lists.item}>
                <BaseSelect.ItemText className={lists.itemText}>{option.label}</BaseSelect.ItemText>
                <BaseSelect.ItemIndicator>
                  <Icon name="check" />
                </BaseSelect.ItemIndicator>
              </BaseSelect.Item>
            ))}
          </BaseSelect.List>
        </BaseSelect.Popup>
      </BaseSelect.Positioner>
    </BaseSelect.Portal>
  );
}

/** Choice from a short list; use `Combobox` when it needs a search. */
export function Select<Value extends string | number>({
  options,
  value,
  onValueChange,
  placeholder = 'Choose',
  appearance = 'box',
  ...field
}: SelectProps<Value>): ReactNode {
  return (
    <Field {...field} nativeLabel={false}>
      <BaseSelect.Root
        // A modal list hides the page from assistive technology while its controls stay focusable.
        modal={false}
        items={options}
        value={value}
        onValueChange={(next) => {
          if (next !== null) {
            onValueChange(next);
          }
        }}
      >
        <Trigger appearance={appearance}>
          <BaseSelect.Value className={styles.value} placeholder={placeholder} />
        </Trigger>
        <Popup options={options} />
      </BaseSelect.Root>
    </Field>
  );
}

/** Choice of any number of a short list, such as the sources of a job; shown joined by commas. */
export function MultiSelect<Value extends string | number>({
  options,
  value,
  onValueChange,
  placeholder = 'Choose',
  appearance = 'box',
  ...field
}: MultiSelectProps<Value>): ReactNode {
  const chosen = options.filter((option) => value.includes(option.value));
  return (
    <Field {...field} nativeLabel={false}>
      <BaseSelect.Root
        multiple
        modal={false}
        items={options}
        value={[...value]}
        onValueChange={onValueChange}
      >
        <Trigger appearance={appearance}>
          <span className={styles.value} data-placeholder={chosen.length === 0 || undefined}>
            {chosen.length === 0 ? placeholder : chosen.map(({ label }) => label).join(', ')}
          </span>
        </Trigger>
        <Popup options={options} />
      </BaseSelect.Root>
    </Field>
  );
}
