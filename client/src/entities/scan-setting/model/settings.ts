import type { ScanSettingsChange, ScanSettingsOut, ScanSettingsValues } from '@/shared/api';

/** What the worker goes by, with the defaults. The wire models are the domain. */
export type ScanSettings = ScanSettingsOut;
export type SettingName = keyof ScanSettingsValues;
export type SettingsChange = ScanSettingsChange;
