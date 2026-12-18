import { spawnSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { MESSAGE_LIMIT } from './reporter';

const ROOT = join(__dirname, '..');

/** Runs Playwright on `specs` (name -> source, in <dir>/specs) in a phone and a desktop project with the QA reporter. */
function run(dir: string, specs: Record<string, string>) {
  mkdirSync(join(dir, 'specs'), { recursive: true });
  for (const [name, source] of Object.entries(specs)) writeFileSync(join(dir, 'specs', name), source);
  const out = join(dir, 'part.json');
  writeFileSync(join(dir, 'config.ts'), `
    import { defineConfig } from '@playwright/test';
    export default defineConfig({
      testDir: './specs',
      testMatch: '*.spec.ts',
      outputDir: './out',
      projects: [{ name: 'phone' }, { name: 'desktop' }],
      reporter: [[${JSON.stringify(join(__dirname, 'reporter.ts'))}, { outputFile: ${JSON.stringify(out)} }]],
    });
  `);
  const done = spawnSync(join(ROOT, 'node_modules', '.bin', 'playwright'), ['test', '-c', join(dir, 'config.ts')],
    { cwd: dir, encoding: 'utf-8', env: { ...process.env, CI: '1' } });
  return { status: done.status, part: JSON.parse(readFileSync(out, 'utf-8')) };
}

test('counts every test once per project and keeps failures with file and title path', async ({}, testInfo) => {
  const { status, part } = run(testInfo.outputPath('run'), {
    'a.spec.ts': `
      import { expect, test } from '@playwright/test';
      test('ok', () => {});
      test.skip('skipped', () => {});
      test.describe('group', () => {
        test('bad', () => { expect(1, 'one is not two').toBe(2); });
      });
      test('long', () => { throw new Error('x'.repeat(5000)); });
    `,
  });
  expect(status).not.toBe(0);
  expect(part.passed).toBe(false);
  expect(part.setup_error).toBeNull();
  expect(part.counts).toEqual({ passed: 2, failed: 4, errors: 0, skipped: 2 });
  // Paths are relative to the config's directory (the repository root for playwright.config.ts).
  const file = 'specs/a.spec.ts';
  expect(part.failures.map((f: { test: string }) => f.test).sort()).toEqual([
    `${file} › desktop › group › bad`, `${file} › desktop › long`,
    `${file} › phone › group › bad`, `${file} › phone › long`,
  ]);
  const bad = part.failures.find((f: { test: string }) => f.test === `${file} › phone › group › bad`);
  expect(bad.message).toContain('one is not two');
  expect(bad.message).not.toContain('\u001b[');
  const long = part.failures.find((f: { test: string }) => f.test === `${file} › phone › long`);
  expect(long.message).toHaveLength(MESSAGE_LIMIT);
});

test('passes when nothing failed', async ({}, testInfo) => {
  const { status, part } = run(testInfo.outputPath('run'), {
    'a.spec.ts': `
      import { test } from '@playwright/test';
      test('ok', () => {});
      test.skip('skipped', () => {});
    `,
  });
  expect(status).toBe(0);
  expect(part).toEqual({ passed: true, counts: { passed: 2, failed: 0, errors: 0, skipped: 2 }, failures: [],
    setup_error: null });
});

test('counts an error outside any test, such as a spec that does not load', async ({}, testInfo) => {
  const { part } = run(testInfo.outputPath('run'), {
    'a.spec.ts': `
      import { test } from '@playwright/test';
      test('ok', () => {});
    `,
    'broken.spec.ts': `throw new Error('cannot load');`,
  });
  expect(part.passed).toBe(false);
  expect(part.counts.errors).toBe(1);
  expect(part.failures).toEqual([
    { test: 'specs/broken.spec.ts', message: expect.stringContaining('cannot load') },
  ]);
});
