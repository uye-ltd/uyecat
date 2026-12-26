import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { settingsQueries, useSettingsRepository } from '@/entities/scan-setting';
import type { ScanSettings, SettingsChange } from '@/entities/scan-setting';
import { getErrorMessage } from '@/shared/api';
import { Checkbox, QueryView } from '@/shared/ui';

import { SWITCHES } from '../model/switches';

import { SettingRow } from './setting-row';

import styles from './settings-form.module.css';

const LONG_JOB = {
  name: 'notify_long_job_minutes',
  label: 'Long job, in minutes',
  meaning: 'A job that ran at least this long is worth a message when it ends.',
} as const;

/** One box for each kind of message, saved as it is ticked. */
function Switches({ settings }: { readonly settings: ScanSettings }): ReactNode {
  const repository = useSettingsRepository();
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (changes: SettingsChange) => repository.change(changes),
    onSuccess: (next) => {
      client.setQueryData(settingsQueries.current(repository).queryKey, next);
    },
  });
  return (
    <div className={styles.row}>
      {SWITCHES.map(({ name, label }) => (
        <Checkbox
          key={name}
          label={label}
          checked={settings[name]}
          disabled={save.isPending}
          onCheckedChange={(checked) => {
            save.mutate({ [name]: checked });
          }}
        />
      ))}
      {save.isError && <p role="alert">{getErrorMessage(save.error)}</p>}
    </div>
  );
}

/** Which messages are sent to Telegram. */
export function NotificationSettings(): ReactNode {
  const settings = useQuery(settingsQueries.current(useSettingsRepository()));
  return (
    <QueryView query={settings} loading="Loading what is sent" failure="Could not load them">
      {(data) => (
        <>
          <Switches settings={data} />
          <SettingRow field={LONG_JOB} settings={data} />
        </>
      )}
    </QueryView>
  );
}
