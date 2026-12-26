import type { ReactNode } from 'react';

import type { GoalOption, GoalSpec, Repeat, SourceId } from '@/entities/job';
import { Checkbox, RadioGroup, sourceName, TextField } from '@/shared/ui';

import { optionRows, optionValue } from '../model/sentence';
import type { Draft, OptionRow, OptionValue } from '../model/sentence';

import styles from './job-form.module.css';

const NAMES: Readonly<Record<string, string>> = {
  include_groups: 'Release groups',
  full_tracks: 'Track details',
  scope: 'Whose releases',
  refetch: 'Stored data',
  strict: 'Shared releases',
  exact: 'Spelling',
  year_from: 'From year',
  year_to: 'To year',
};

const FLAGS: Readonly<Record<string, string>> = {
  full_tracks: 'ISRC of every track',
  refetch: 'Fetch again',
  strict: 'Leave them out',
  exact: 'Exactly as written',
};

const CHOICES: Readonly<Record<string, string>> = {
  album: 'Albums',
  single: 'Singles and EPs',
  compilation: 'Compilations',
  appears_on: 'Appears on',
  primary: 'First artist credited',
  all: 'All artists credited',
};

const nameOf = (option: GoalOption): string =>
  NAMES[option.name] ?? option.name.replaceAll('_', ' ');

interface ControlProps {
  readonly option: GoalOption;
  readonly value: OptionValue;
  readonly onChange: (value: OptionValue) => void;
}

function Choices({ option, value, onChange }: ControlProps): ReactNode {
  const chosen = Array.isArray(value) ? value : [];
  return (
    <div role="group" aria-label={nameOf(option)} className={styles.choices}>
      {option.choices.map((choice) => (
        <Checkbox
          key={choice}
          label={CHOICES[choice] ?? choice}
          checked={chosen.includes(choice)}
          onCheckedChange={(checked) => {
            const next = option.choices.filter((item) =>
              item === choice ? checked : chosen.includes(item),
            );
            // One at least.
            if (next.length > 0) {
              onChange(next);
            }
          }}
        />
      ))}
    </div>
  );
}

function Number_({ option, value, onChange }: ControlProps): ReactNode {
  return (
    <TextField
      label={nameOf(option)}
      hideLabel
      type="number"
      inputMode="numeric"
      min={option.minimum ?? undefined}
      max={option.maximum ?? undefined}
      placeholder="any"
      value={typeof value === 'number' ? value : ''}
      onChange={(event) => {
        const text = event.currentTarget.value;
        onChange(text === '' ? null : Math.trunc(Number(text)));
      }}
    />
  );
}

const CONTROLS: Readonly<Record<GoalOption['type'], (props: ControlProps) => ReactNode>> = {
  flag: ({ option, value, onChange }) => (
    <Checkbox
      label={FLAGS[option.name] ?? nameOf(option)}
      checked={value === true}
      onCheckedChange={onChange}
    />
  ),
  number: Number_,
  choice: ({ option, value, onChange }) => (
    <RadioGroup
      label={nameOf(option)}
      hideLabel
      options={option.choices.map((choice) => ({
        value: choice,
        label: CHOICES[choice] ?? choice,
      }))}
      value={String(value)}
      onValueChange={onChange}
    />
  ),
  choices: Choices,
};

function only(row: OptionRow, sources: readonly SourceId[]): string {
  return row.sources.length === sources.length
    ? ''
    : ` (${row.sources.map(sourceName).join(' and ')} only)`;
}

const REPEATS: readonly { readonly value: Repeat | 'never'; readonly label: string }[] = [
  { value: 'never', label: 'Never' },
  { value: 'day', label: 'Daily' },
  { value: 'week', label: 'Weekly' },
  { value: 'month', label: 'Monthly' },
];

/** Every other parameter of the job, one line each, as far as the sources chosen have them. */
export function Options({
  draft,
  spec,
  onChange,
}: {
  readonly draft: Draft;
  readonly spec: GoalSpec;
  readonly onChange: (draft: Draft) => void;
}): ReactNode {
  return (
    <div className={styles.options}>
      {optionRows(draft, spec).map((row) => {
        const Control = CONTROLS[row.option.type];
        return (
          <div key={row.option.name} className={styles.option}>
            <span className={styles.key}>{nameOf(row.option)}</span>
            <div className={styles.value}>
              <Control
                option={row.option}
                value={optionValue(draft, row.option)}
                onChange={(value) => {
                  onChange({ ...draft, options: { ...draft.options, [row.option.name]: value } });
                }}
              />
              <span className={styles.help}>
                {row.option.help}
                {only(row, draft.sources)}
              </span>
            </div>
          </div>
        );
      })}
      {spec.repeatable && (
        <div className={styles.option}>
          <span className={styles.key}>Repeat</span>
          <div className={styles.value}>
            <RadioGroup
              label="Repeat"
              hideLabel
              options={REPEATS}
              value={draft.repeat ?? 'never'}
              onValueChange={(value) => {
                onChange({ ...draft, repeat: value === 'never' ? null : value });
              }}
            />
            <span className={styles.help}>A repeat looks only for what is new</span>
          </div>
        </div>
      )}
    </div>
  );
}
