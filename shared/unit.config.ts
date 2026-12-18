/** Unit tests of the shared code (test.sh): `npx playwright test -c shared/unit.config.ts`. No browser needed. */
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: '.',
  testMatch: '*.test.ts',
  outputDir: '../test-results/unit',
  forbidOnly: true,
  reporter: 'list',
});
