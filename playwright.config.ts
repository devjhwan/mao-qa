/**
 * Playwright Test for MAO projects. Specs are the *.spec.ts files under projects/<id>/; shared code is in shared/.
 *
 * `python -m lib.serve <id> -- npx playwright test` starts the project and sets QA_PROJECT (only that project's
 * specs run) and QA_BASE_URL (the started container). Without QA_PROJECT every project's specs are found
 * (test.sh lists them). Every test runs in the phone and the desktop project.
 */
import { defineConfig, devices } from '@playwright/test';

const project = process.env.QA_PROJECT;

export default defineConfig({
  testDir: project ? `projects/${project}` : 'projects',
  testMatch: '**/*.spec.ts',
  outputDir: 'test-results',
  forbidOnly: true,
  retries: 0,
  reporter: [
    ['list'],
    ['html', { outputFolder: 'playwright-report', open: 'never' }],
    ['./shared/reporter.ts', { outputFile: process.env.QA_PLAYWRIGHT_RESULT ?? 'playwright-result.json' }],
  ],
  use: {
    baseURL: process.env.QA_BASE_URL,
    screenshot: 'on',
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
  },
  projects: [
    {
      name: 'phone',
      use: {
        browserName: 'chromium',
        viewport: { width: 390, height: 844 },
        deviceScaleFactor: 3,
        isMobile: true,
        hasTouch: true,
      },
    },
    {
      name: 'desktop',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } },
    },
  ],
});
