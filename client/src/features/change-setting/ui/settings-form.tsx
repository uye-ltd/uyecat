import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { settingsQueries, useSettingsRepository } from '@/entities/scan-setting';
import { QueryView } from '@/shared/ui';

import { SETTING_FIELDS } from '../model/fields';

import { SettingRow } from './setting-row';

/** Every scan setting. The worker reads them with each step it takes. */
export function SettingsForm(): ReactNode {
  const settings = useQuery(settingsQueries.current(useSettingsRepository()));
  return (
    <QueryView query={settings} loading="Loading the settings" failure="Could not load them">
      {(data) =>
        SETTING_FIELDS.map((field) => <SettingRow key={field.name} field={field} settings={data} />)
      }
    </QueryView>
  );
}
