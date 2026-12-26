import { Toast } from '@base-ui/react/toast';

/** Message about something that has just happened. */
export interface ToastMessage {
  /** What happened, in the words of the key that did it: "Published" after "Publish". */
  readonly title: string;
  readonly description?: string | undefined;
  /** Red border, for a failure; it interrupts a screen reader. */
  readonly danger?: boolean | undefined;
  readonly action?: { readonly label: string; readonly onSelect: () => void } | undefined;
}

/** Returns a function that shows a short message in the corner; needs `UiProvider`. */
export function useToast(): (message: ToastMessage) => void {
  const { add } = Toast.useToastManager();
  return ({ title, description, danger = false, action }) => {
    add({
      title,
      description,
      ...(danger ? { type: 'danger', priority: 'high' } : {}),
      ...(action === undefined
        ? {}
        : { actionProps: { children: action.label, onClick: action.onSelect } }),
    });
  };
}
