import type { SwitchName } from '@/entities/scan-setting';

/** The kinds of message that can be switched off, in words. */
export const SWITCHES: readonly { readonly name: SwitchName; readonly label: string }[] = [
  { name: 'notify_failures', label: 'Tell me when a job, a build or a reparse has failed' },
  { name: 'notify_finished', label: 'Tell me, without sound, when a long job has finished' },
  { name: 'notify_login', label: 'Tell me when Spotify refuses to renew the login' },
];
