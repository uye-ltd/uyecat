# features layer

Actions that change something: forms (TanStack Form) and mutations. Name slices `<verb>-<noun>`.

- `model/`: mutation hooks on an entity port that invalidate its queries.
- `ui/`: components that use them.
- Show failures with `getErrorMessage()`, in an alert or a toast; it adds `retry_at`.
- May import entities and shared only. No router.
