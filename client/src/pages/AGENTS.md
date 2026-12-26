# pages layer

One slice per route (`pages/<name>/ui/<name>-page.tsx`, exported from `index.ts`).

- A layer holds at most 20 slices (Steiger), so the pages of a subject are grouped: `collection/` and `jobs/`. A new group goes into `boundaries/elements` of `eslint.config.ts`.
- Start a page with its `h1`. Lay it out with `Panel`s.
- A page reads queries of entities and composes features and widgets. Parts used by one page stay in its `ui/`; move one to `widgets/` when a second page needs it.
- Route params and search reach a page as props from `app`.
- May not import other pages or `app`.
- `kit` holds the component samples at `/_kit`, in development only.
