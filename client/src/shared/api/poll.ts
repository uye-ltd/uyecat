/** Used until an answer has said when to ask again, and after a failed one. */
const FALLBACK_SECONDS = 30;

/**
 * `refetchInterval` of a query whose answer says when to ask again. TanStack Query does not poll
 * while the tab is hidden, and reads again when it is shown.
 */
export function pollAfter<Data>(seconds: (data: Data) => number) {
  return (query: { readonly state: { readonly data: Data | undefined } }): number => {
    const { data } = query.state;
    return (data === undefined ? FALLBACK_SECONDS : seconds(data)) * 1000;
  };
}
