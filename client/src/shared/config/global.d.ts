declare global {
  interface Window {
    /** Written by `/config.js` before the application bundle runs. */
    __APP_CONFIG__?: Record<string, string>;
  }
}

export {};
