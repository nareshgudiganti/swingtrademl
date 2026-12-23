// Browser tests (qa1) and accessibility checks (qa10). See docs/QUALITY-CHECKS.md.
//
// The app is built once and served by `vite preview`; every /api/v1 call is answered by e2e/support/mockApi.ts,
// so no backend, database or Kite login is ever needed, and nothing can reach production.
import { defineConfig, devices } from '@playwright/test'

// GitHub CI and a plain local run use port 4174 and build into dist-e2e/, exactly as before. To run beside another
// session, set E2E_PORT (for example E2E_PORT=4191 npm run e2e): that run gets its own build folder and its own
// results folder, so it never overwrites another run's files (Playwright empties its results folder at the start).
// A server already listening on the port is never reused unless E2E_REUSE_SERVER=1 asks for it, so a run cannot
// silently test another session's build; if the port is taken the run stops with a clear message instead.
const DEFAULT_PORT = 4174
const PORT = Number(process.env.E2E_PORT || DEFAULT_PORT)
if (!Number.isInteger(PORT) || PORT < 1024 || PORT > 65535) {
  throw new Error(`E2E_PORT must be a whole number from 1024 to 65535, not "${process.env.E2E_PORT}".`)
}
const OWN = PORT === DEFAULT_PORT ? '' : `-${PORT}`
const OUT_DIR = `dist-e2e${OWN}`
const REUSE_SERVER = !process.env.CI && process.env.E2E_REUSE_SERVER === '1'

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  outputDir: `test-results${OWN}`,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 2 : undefined,
  // The repo is public: keep the plain list output only. No traces, screenshots or videos are saved.
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    // The PWA service worker would answer requests itself, out of reach of the fake backend.
    serviceWorkers: 'block',
    timezoneId: 'Asia/Kolkata',
    locale: 'en-IN',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    // Same-origin API base, so the fake backend sees every call. Built into its own folder so the
    // normal dist/ (and another port's test build) is never overwritten.
    command: `npx vite build --outDir ${OUT_DIR} --emptyOutDir && npx vite preview --outDir ${OUT_DIR} --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}`,
    // The browser tests were written against the Classic look (hidden in the real app), so keep it on here.
    env: { VITE_API_BASE_URL: '/api/v1', VITE_CLASSIC_LOOK: 'on' },
    reuseExistingServer: REUSE_SERVER,
    timeout: 180_000,
  },
})
