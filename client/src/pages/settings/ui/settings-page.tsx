import type { ReactNode } from 'react';

import { NotificationSettings, SettingsForm } from '@/features/change-setting';
import { SpotifyAccount } from '@/features/connect-spotify';
import { BuildState, NotificationState, ReparseState } from '@/features/request-build';
import { Panel } from '@/shared/ui';

import { SourceKeys } from './source-keys';

import styles from './settings-page.module.css';

/** The login to Spotify, the keys of the sources, the catalog, notifications and scans. */
export function SettingsPage(): ReactNode {
  return (
    <div className={styles.page}>
      <h1>Settings</h1>
      <Panel title="Spotify account">
        <SpotifyAccount />
      </Panel>
      <Panel title="Sources">
        <SourceKeys />
      </Panel>
      <Panel title="Catalog">
        <div className={styles.body}>
          <BuildState />
          <p className={styles.note}>
            Parsing stored responses again applies the current parsers to what the sources have
            answered before. It sends them no request.
          </p>
          <ReparseState />
        </div>
      </Panel>
      <Panel title="Telegram">
        <div className={styles.body}>
          <NotificationState />
          <p className={styles.note}>
            What needs attention is on the front page too, with or without Telegram.
          </p>
        </div>
        <NotificationSettings />
      </Panel>
      <Panel title="Scans">
        <SettingsForm />
      </Panel>
    </div>
  );
}
