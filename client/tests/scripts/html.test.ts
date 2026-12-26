import { describe, expect, it } from 'vitest';

import { escapeHtml } from '../../scripts/html';

describe('escapeHtml', () => {
  it('escapes markup characters', () => {
    expect(escapeHtml(`Tom & Jerry's <"app">`)).toBe(
      'Tom &amp; Jerry&#39;s &lt;&quot;app&quot;&gt;',
    );
  });
});
