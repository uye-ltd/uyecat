import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import type { ReactNode } from 'react';

import { overviewQueries, useOverviewRepository } from '@/entities/overview';
import { settingsQueries, useSettingsRepository } from '@/entities/scan-setting';
import type { ScanSettings, SettingsChange } from '@/entities/scan-setting';
import { getErrorMessage } from '@/shared/api';
import { formatCount } from '@/shared/lib/time';
import { Button, TextField } from '@/shared/ui';

import type { SettingField } from '../model/fields';
import { parseValue, valueText } from '../model/value';

import styles from './settings-form.module.css';

/** The words of the server without the name of the field, which the row already says. */
const reason = (message: string, name: string): string => message.replace(`${name}: `, '');

/** What is wrong with the value: not a number here, or refused by the server. */
function problemOf(invalid: boolean, failed: Error | null, name: string): string | undefined {
  if (invalid) {
    return 'Enter a whole number.';
  }
  return failed === null ? undefined : reason(getErrorMessage(failed), name);
}

/** One setting: its value, saved by itself, and the way back to the default. */
export function SettingRow({
  field: { name, label, meaning, optional = false },
  settings,
}: {
  readonly field: SettingField;
  readonly settings: ScanSettings;
}): ReactNode {
  const repository = useSettingsRepository();
  const overview = useOverviewRepository();
  const client = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);
  const save = useMutation({
    mutationFn: (changes: SettingsChange) => repository.change(changes),
    onSuccess: async (next) => {
      setDraft(null);
      client.setQueryData(settingsQueries.current(repository).queryKey, next);
      // The ceilings are shown on the dashboard too.
      await client.invalidateQueries(overviewQueries.current(overview));
    },
  });
  const stored = valueText(settings[name]);
  const fallback = settings.defaults[name];
  const shown = draft ?? stored;
  const change = (value: number | null) => {
    save.mutate({ [name]: value });
  };
  const submit = () => {
    const value = parseValue(shown);
    setInvalid(value === undefined);
    if (value !== undefined) {
      change(value);
    }
  };
  const error = problemOf(invalid, save.error, name);
  return (
    <form
      className={styles.row}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <TextField
        label={label}
        inputMode="numeric"
        placeholder={optional ? 'No limit' : undefined}
        hint={meaning}
        error={error}
        value={shown}
        onChange={(event) => {
          setDraft(event.target.value);
          setInvalid(false);
          save.reset();
        }}
      />
      <div className={styles.keys}>
        <Button
          type="submit"
          disabled={shown === stored || save.isPending}
          aria-label={`Save: ${label}`}
        >
          Save
        </Button>
        <Button
          variant="quiet"
          disabled={settings[name] === fallback || save.isPending}
          aria-label={`Back to default: ${label}`}
          onClick={() => {
            setInvalid(false);
            change(fallback);
          }}
        >
          Back to default
        </Button>
        <span className={styles.fallback}>
          Default: {fallback === null ? 'no limit' : formatCount(fallback)}
        </span>
      </div>
    </form>
  );
}
