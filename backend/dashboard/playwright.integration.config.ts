import { defineConfig } from '@playwright/test';
import config from './playwright.sos.config';

// Full acceptance suite on the isolated ports shared by the SOS harness.
export default defineConfig({ ...config, testMatch: '*.spec.ts' });
