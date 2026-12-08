/// <reference types="vitest/config" />
// Isolated M4 prototype (#320). Its own Vite app: the production build (frontend/) never sees it, and it never sees
// the app's API client. The only files it may take from frontend/ are the ones in REUSE: the design-system CSS and
// pure modules with no network code. Anything else from frontend/ fails the build (see isolationGuard).
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

const here = path.dirname(fileURLToPath(import.meta.url))
const frontend = path.resolve(here, '../../frontend')

/** Files from the real app the prototype reuses. Pure: no fetch, no API client, no storage of real accounts. */
export const REUSE = [
  'src/trademind/trademind.css',
  'src/trademind/newlook.css',
  'src/trademind/newlook-w2.css',
  'src/trademind/scoreText.ts',
  'src/api/stockIntelligence.ts',
].map((p) => path.resolve(frontend, p).toLowerCase())

export function allowedFromFrontend(resolved: string): boolean {
  const p = path.resolve(resolved.split('?')[0]!).toLowerCase()
  if (!p.startsWith(frontend.toLowerCase() + path.sep)) return true // not from the app at all
  if (p.includes(`${path.sep}node_modules${path.sep}`)) return true
  return REUSE.includes(p)
}

function isolationGuard(): Plugin {
  return {
    name: 'prototype-isolation-guard',
    enforce: 'pre',
    async resolveId(source, importer, options) {
      if (!importer || source.startsWith('\0')) return null
      const r = await this.resolve(source, importer, { ...options, skipSelf: true })
      if (r && !r.external && !allowedFromFrontend(r.id)) {
        this.error(`Prototype isolation: "${source}" (from ${importer}) is an app file outside the REUSE list.`)
      }
      return r
    },
  }
}

export default defineConfig({
  root: here,
  plugins: [isolationGuard(), react()],
  resolve: { dedupe: ['react', 'react-dom'] },
  server: { port: 5199, strictPort: true, fs: { allow: [here, frontend] } },
  preview: { port: 5199, strictPort: true },
  build: { outDir: 'dist', emptyOutDir: true },
  test: { environment: 'node', include: ['src/**/*.test.ts', 'src/**/*.test.tsx'] },
})
