import type { ScanSettings, SettingsChange } from './settings';

/** Port for the scan settings. */
export interface SettingsRepository {
  read(): Promise<ScanSettings>;
  /** Changes what is given; null lifts a daily ceiling. */
  change(changes: SettingsChange): Promise<ScanSettings>;
}
