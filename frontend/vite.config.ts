import { readFileSync } from 'node:fs'
import path from 'node:path'

import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Where the backend listens. Only change it when port 8000 is busy: API_PROXY_TARGET=... make frontend-dev
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://localhost:8000'

interface HostHeaders {
  headers: { source: string; headers: { key: string; value: string }[] }[]
}

// The production headers live in vercel.json; preview serves the same ones so the CSP can be
// tried locally. The dev server goes without, because hot reload injects an inline script.
const hostHeaders = JSON.parse(
  readFileSync(path.resolve(import.meta.dirname, 'vercel.json'), 'utf8'),
) as HostHeaders
const previewHeaders = Object.fromEntries(
  hostHeaders.headers.flatMap((rule) => rule.headers.map(({ key, value }) => [key, value])),
)

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': path.resolve(import.meta.dirname, 'src') },
  },
  server: {
    // Same-origin API in development, as in production (ADR-008). The refresh cookie is then
    // first-party and the browser sends the page's own origin, which the backend checks.
    proxy: { '/api': apiTarget },
  },
  preview: { headers: previewHeaders },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
  },
})
