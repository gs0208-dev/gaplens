import { describe, expect, it } from 'vitest'

import indexHtml from '../../index.html?raw'
import vercel from '../../vercel.json'

const headers = Object.fromEntries(
  vercel.headers.flatMap((rule) => rule.headers.map(({ key, value }) => [key, value])),
)

// The directives docs/security.md requires, word for word.
const REQUIRED_DIRECTIVES = [
  "default-src 'self'",
  "script-src 'self'",
  "connect-src 'self'",
  "img-src 'self' data:",
  "font-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
]

describe('the host headers', () => {
  it('apply to every path', () => {
    expect(vercel.headers.map((rule) => rule.source)).toEqual(['/(.*)'])
  })

  it('carry the content security policy from the security docs', () => {
    const directives = (headers['Content-Security-Policy'] ?? '').split(';').map((d) => d.trim())
    expect(directives.sort()).toEqual([...REQUIRED_DIRECTIVES].sort())
  })

  it('carry the other security headers', () => {
    expect(headers).toMatchObject({
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'Strict-Transport-Security': 'max-age=63072000; includeSubDomains',
    })
  })

  it('need no inline script, because script-src allows none', () => {
    const scripts = [...indexHtml.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)]
    expect(scripts.length).toBeGreaterThan(0)
    for (const [, attributes, body] of scripts) {
      expect(attributes).toMatch(/\bsrc=/)
      expect(body?.trim()).toBe('')
    }
  })
})
