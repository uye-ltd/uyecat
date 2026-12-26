import { describe, expect, it } from 'vitest';

import { parseSecurityHeaders, readSecurityHeaders } from '../../scripts/security-headers';

describe('parseSecurityHeaders', () => {
  it('reads add_header directives and substitutes variables', () => {
    const snippet = [
      '# comment',
      'add_header Content-Security-Policy "connect-src ${SRC}" always;',
      'add_header X-Content-Type-Options "nosniff" always;',
    ].join('\n');

    expect(parseSecurityHeaders(snippet, { SRC: "'self'" })).toEqual({
      'Content-Security-Policy': "connect-src 'self'",
      'X-Content-Type-Options': 'nosniff',
    });
  });

  it('rejects an unknown variable', () => {
    expect(() => parseSecurityHeaders('add_header X "${MISSING}";', {})).toThrow(/MISSING/);
  });
});

describe('readSecurityHeaders', () => {
  it('returns the production CSP with the page origin as the API origin', () => {
    expect(readSecurityHeaders()['Content-Security-Policy']).toContain("default-src 'self';");
  });

  it('sends the referrer policy of an ordinary page', () => {
    expect(readSecurityHeaders()['Referrer-Policy']).toBe('strict-origin-when-cross-origin');
  });

  it('allows the Spotify player its script, frame and calls, and nothing more', () => {
    const policy = readSecurityHeaders()['Content-Security-Policy'] ?? '';
    const directives = Object.fromEntries(
      policy.split(';').map((part) => {
        const [name = '', ...sources] = part.trim().split(' ');
        return [name, sources.join(' ')];
      }),
    );

    expect(directives['script-src']).toBe("'self' https://sdk.scdn.co");
    expect(directives['frame-src']).toBe('https://sdk.scdn.co');
    expect(directives['connect-src']).toBe("'self' https://api.spotify.com");
    expect(directives['style-src']).toBe("'self'");
    expect(directives).not.toHaveProperty('media-src');
  });

  it('allows cover images from the hosts of the sources and no other', () => {
    const policy = readSecurityHeaders()['Content-Security-Policy'];

    expect(policy).toContain(
      "img-src 'self' data: https://i.scdn.co https://f4.bcbits.com https://i.discogs.com;",
    );
  });
});
