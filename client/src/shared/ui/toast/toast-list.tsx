import { Toast } from '@base-ui/react/toast';
import type { ReactNode } from 'react';

import { Button } from '../button';
import { Icon } from '../icon';

import styles from './toast.module.css';

/** Draws the messages sent with `useToast` in the corner of the screen. */
export function ToastList(): ReactNode {
  const { toasts } = Toast.useToastManager();
  return (
    <Toast.Portal>
      <Toast.Viewport className={styles.viewport}>
        {toasts.map((toast) => (
          <Toast.Root key={toast.id} toast={toast} className={styles.toast}>
            <Toast.Content className={styles.content}>
              <div className={styles.text}>
                <Toast.Title className={styles.title} />
                <Toast.Description className={styles.description} />
              </div>
              {toast.actionProps !== undefined && <Toast.Action render={<Button size="sm" />} />}
              <Toast.Close
                render={
                  <Button variant="quiet" size="sm" square aria-label="Dismiss">
                    <Icon name="close" />
                  </Button>
                }
              />
            </Toast.Content>
          </Toast.Root>
        ))}
      </Toast.Viewport>
    </Toast.Portal>
  );
}
