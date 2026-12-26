import type { ScanSettingsChange, ScanSettingsOut, ScanSettingsValues } from '@/shared/api';

/** What the worker goes by, with the defaults. The wire models are the domain. */
export type ScanSettings = ScanSettingsOut;
/** The settings that are on or off. */
export type SwitchName = 'notify_failures' | 'notify_finished' | 'notify_login';
/** The settings that are numbers. */
export type SettingName = Exclude<keyof ScanSettingsValues, SwitchName>;
export type SettingsChange = ScanSettingsChange;
