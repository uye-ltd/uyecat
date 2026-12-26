import { CSPProvider } from '@base-ui/react/csp-provider';
import { Toast } from '@base-ui/react/toast';
import { Tooltip } from '@base-ui/react/tooltip';
import type { ReactNode } from 'react';

import { ToastList } from '../toast';

/** What the components need around the application: toasts, shared tooltip delay, and the CSP. */
export function UiProvider({ children }: { readonly children: ReactNode }): ReactNode {
  return (
    // The CSP refuses inline <style> elements.
    <CSPProvider disableStyleElements>
      <Tooltip.Provider delay={400}>
        <Toast.Provider timeout={6000}>
          {children}
          <ToastList />
        </Toast.Provider>
      </Tooltip.Provider>
    </CSPProvider>
  );
}
