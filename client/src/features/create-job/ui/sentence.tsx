import type { ReactNode } from 'react';

import type { GoalSpec } from '@/entities/job';
import { MultiSelect, Select, sourceName, TextField } from '@/shared/ui';

import {
  needsName,
  relationOptions,
  specOf,
  SUBJECT_LABELS,
  whatOf,
  whatOptions,
  withGoal,
  withWhat,
} from '../model/sentence';
import type { Draft } from '../model/sentence';

import styles from './job-form.module.css';

interface SentenceProps {
  readonly draft: Draft;
  readonly goals: readonly GoalSpec[];
  readonly spec: GoalSpec;
  readonly onChange: (draft: Draft) => void;
}

function Sources({ draft, spec, onChange }: SentenceProps): ReactNode {
  const options = spec.sources.map(({ source }) => ({ value: source, label: sourceName(source) }));
  if (options.length === 1) {
    return <span className={styles.word}>{options[0]?.label}</span>;
  }
  return (
    <MultiSelect
      label="Sources"
      hideLabel
      appearance="sentence"
      placeholder="choose sources"
      options={options}
      value={draft.sources}
      onValueChange={(sources) => {
        // In the order of the goal, whatever the order they were ticked in.
        onChange({
          ...draft,
          sources: options.map(({ value }) => value).filter((source) => sources.includes(source)),
        });
      }}
    />
  );
}

function Name({ draft, spec, onChange }: SentenceProps): ReactNode {
  if (!needsName(spec)) {
    return null;
  }
  const label = SUBJECT_LABELS[spec.subject ?? ''] ?? 'Name or link';
  return (
    <TextField
      label={label}
      hideLabel
      appearance="sentence"
      placeholder={label.toLowerCase()}
      value={draft.query}
      size={Math.max(label.length, draft.query.length + 2)}
      autoComplete="off"
      onChange={(event) => {
        onChange({ ...draft, query: event.currentTarget.value });
      }}
    />
  );
}

/** The job as an English sentence whose words are the fields. */
export function Sentence(props: SentenceProps): ReactNode {
  const { draft, goals, spec, onChange } = props;
  const what = whatOf(draft);
  return (
    <div className={styles.sentence} role="group" aria-label="The job as a sentence">
      <Select
        label="What to collect"
        hideLabel
        appearance="sentence"
        options={whatOptions(what)}
        value={what}
        onValueChange={(next) => {
          onChange(withWhat(draft, next, goals));
        }}
      />
      <Select
        label="Of whom"
        hideLabel
        appearance="sentence"
        options={relationOptions(what, goals)}
        value={draft.goal}
        onValueChange={(goal) => {
          const next = specOf(goals, goal);
          if (next !== undefined) {
            onChange(withGoal(draft, next, spec));
          }
        }}
      />
      <Name {...props} />
      <span className={styles.word}>from</span>
      <Sources {...props} />
    </div>
  );
}
