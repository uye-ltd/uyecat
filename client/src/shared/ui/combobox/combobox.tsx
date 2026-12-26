import { Combobox as BaseCombobox } from '@base-ui/react/combobox';
import type { ReactNode } from 'react';

import { Field } from '../field';
import type { FieldProps } from '../field';
import { Icon } from '../icon';

import controls from '../field/field.module.css';
import lists from '../popup-list/popup-list.module.css';
import styles from './combobox.module.css';

/** One suggestion; `hint` tells apart suggestions with equal labels. */
export interface Suggestion {
  readonly value: string;
  readonly label: string;
  readonly hint?: string | undefined;
}

export interface ComboboxProps extends FieldProps {
  readonly value: Suggestion | null;
  readonly onValueChange: (value: Suggestion | null) => void;
  /** Suggestions for the typed text, already filtered by the caller. */
  readonly suggestions: readonly Suggestion[];
  /** Called with the typed text; the caller waits for a pause and searches. */
  readonly onSearch: (text: string) => void;
  readonly loading?: boolean | undefined;
  readonly placeholder?: string | undefined;
  readonly emptyMessage?: string | undefined;
}

/** Choice from suggestions that are searched as the text is typed. */
export function Combobox({
  value,
  onValueChange,
  suggestions,
  onSearch,
  loading = false,
  placeholder,
  emptyMessage = 'Nothing found',
  ...field
}: ComboboxProps): ReactNode {
  return (
    <Field {...field}>
      <BaseCombobox.Root
        items={suggestions}
        filter={null}
        value={value}
        onValueChange={onValueChange}
        onInputValueChange={(text, details) => {
          // Choosing a suggestion also changes the text; that is not a search.
          if (details.reason === 'input-change') {
            onSearch(text);
          }
        }}
        isItemEqualToValue={(item, other) => item.value === other.value}
      >
        <BaseCombobox.InputGroup className={`${controls.control} ${styles.group}`}>
          <BaseCombobox.Input className={styles.input} placeholder={placeholder} />
          <BaseCombobox.Clear className={styles.clear} aria-label="Clear">
            <Icon name="close" />
          </BaseCombobox.Clear>
        </BaseCombobox.InputGroup>
        <BaseCombobox.Portal>
          <BaseCombobox.Positioner className={lists.positioner} sideOffset={4}>
            <BaseCombobox.Popup className={lists.popup}>
              <BaseCombobox.Status className={lists.status}>
                {loading ? 'Searching' : null}
              </BaseCombobox.Status>
              <BaseCombobox.Empty className={lists.status}>
                {loading ? null : emptyMessage}
              </BaseCombobox.Empty>
              <BaseCombobox.List className={lists.list}>
                {(item: Suggestion) => (
                  <BaseCombobox.Item key={item.value} value={item} className={lists.item}>
                    <span className={lists.itemText}>{item.label}</span>
                    {item.hint !== undefined && <span className={lists.itemHint}>{item.hint}</span>}
                  </BaseCombobox.Item>
                )}
              </BaseCombobox.List>
            </BaseCombobox.Popup>
          </BaseCombobox.Positioner>
        </BaseCombobox.Portal>
      </BaseCombobox.Root>
    </Field>
  );
}
