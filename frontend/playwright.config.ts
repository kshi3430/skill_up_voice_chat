import { defineConfig } from '@playwright/test'

const demo = 'http://127.0.0.1:5272'
const live = 'http://127.0.0.1:5273'
export default defineConfig({
  testDir: 'tests', workers: 2, timeout: 30000,
  use: {
    baseURL: demo,
    permissions: ['microphone'],
    launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
    viewport: { width: 1280, height: 800 },
  },
  webServer: [demo, live].map((url, index) => ({
    url, command: 'npm run dev -- --host 127.0.0.1 --strictPort --port ' + new URL(url).port,
    env: { VITE_API_BASE_URL: index ? live : '' },
  })),
})
