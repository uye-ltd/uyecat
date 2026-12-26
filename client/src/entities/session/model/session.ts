/** Who the visitor is: signed out, signed in without access, or an editor. */
export type Session =
  | { readonly status: 'anonymous' }
  | { readonly status: 'forbidden' }
  | { readonly status: 'editor'; readonly username: string; readonly roles: readonly string[] };
