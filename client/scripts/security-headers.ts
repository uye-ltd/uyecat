import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const SNIPPET = resolve(
  import.meta.dirname,
  '../nginx/templates/snippets/security-headers.conf.template',
);

/** Parses `add_header` directives from an nginx snippet, substituting `${NAME}` from `variables`. */
export function parseSecurityHeaders(
  snippet: string,
  variables: Readonly<Record<string, string>>,
): Record<string, string> {
  const headers: Record<string, string> = {};
  for (const [, name, value] of snippet.matchAll(/^add_header\s+(\S+)\s+"([^"]*)"/gm)) {
    if (name !== undefined && value !== undefined) {
      headers[name] = value.replaceAll(/\$\{(\w+)\}/g, (_match, key: string) => {
        const replacement = variables[key];
        if (replacement === undefined) {
          throw new Error(`Missing value for \${${key}} in the security headers snippet`);
        }
        return replacement;
      });
    }
  }
  return headers;
}

/** Headers the production nginx sends, for `vite preview`; the page origin is the only API origin. */
export function readSecurityHeaders(): Record<string, string> {
  // nginx chooses the referrer policy by the path; the preview sends that of every page but one.
  const snippet = readFileSync(SNIPPET, 'utf8').replace(
    '$uye_referrer_policy',
    'strict-origin-when-cross-origin',
  );
  return parseSecurityHeaders(snippet, { CSP_CONNECT_SRC: "'self'" });
}
