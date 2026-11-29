import { defineConfig } from '@playwright/test';
import config from './playwright.config';

// Separate ports keep an existing dashboard test session undisturbed.
const python = process.env.DASHBOARD_TEST_PYTHON ?? (process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python');
export default defineConfig({
  ...config,
  metadata: { ...config.metadata, testApiUrl: 'http://127.0.0.1:18083' },
  testMatch: 'sos.spec.ts',
  use: { ...config.use, baseURL: 'http://127.0.0.1:15175' },
  webServer: [
    { command: `"${python}" -m uvicorn dashboard_test_server:app --app-dir ../tests --host 127.0.0.1 --port 18083`,
      env: { PYTHONPATH: '..', DASHBOARD_TEST_ORIGIN: 'http://127.0.0.1:15175' }, url: 'http://127.0.0.1:18083/health', reuseExistingServer: false },
    { command: 'npm run dev -- --host 127.0.0.1 --port 15175 --strictPort',
      env: { VITE_BACKEND_URL: 'http://127.0.0.1:18083' }, url: 'http://127.0.0.1:15175', reuseExistingServer: false },
  ],
});
