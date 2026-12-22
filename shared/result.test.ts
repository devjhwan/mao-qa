import { spawnSync } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { build, merge, MESSAGE_LIMIT, read, write, type Counts, type Failure, type Part } from './result';

function part(counts: Partial<Counts>, failures: Failure[] = [], setupError: string | null = null): Part {
  const { project, sha, ...rest } = build('', '', counts, failures, setupError);
  return rest;
}

const SWEEP_FAILURE = { test: 'schemathesis › POST /items', message: 'boom' };
const SWEEP = part({ passed: 3, failed: 1 }, [SWEEP_FAILURE]);
const PLAYWRIGHT = part({ passed: 4, skipped: 2 });

test('build passes when nothing failed or errored', () => {
  expect(build('p', 'abc', { passed: 3, skipped: 1 }, [], null)).toEqual({
    project: 'p', sha: 'abc', passed: true, counts: { passed: 3, failed: 0, errors: 0, skipped: 1 }, failures: [],
    setup_error: null,
  });
});

test('build fails on a failure or an error', () => {
  const failures = [{ test: 't', message: 'm' }];
  expect(build('p', 'abc', { passed: 3, failed: 1 }, failures, null).passed).toBe(false);
  expect(build('p', 'abc', { passed: 3, errors: 1 }, failures, null).passed).toBe(false);
});

test('build cuts failure messages by code point', () => {
  const failures = ['x', '😀'].map((c) => ({ test: c, message: c.repeat(5000) }));
  expect(build('p', 'abc', { failed: 2 }, failures, null).failures).toEqual(
    ['x', '😀'].map((c) => ({ test: c, message: c.repeat(MESSAGE_LIMIT) })));
});

test('a setup error clears counts and failures', () => {
  expect(build('p', 'abc', { errors: 2 }, [{ test: 't', message: 'm' }], 'install failed')).toEqual({
    project: 'p', sha: 'abc', passed: false, counts: { passed: 0, failed: 0, errors: 0, skipped: 0 }, failures: [],
    setup_error: 'install failed',
  });
});

test('merge sums counts and concatenates failures', () => {
  const failure = { test: 'projects/p/a.spec.ts › phone › t', message: 'bad' };
  expect(merge('p', 'abc', { playwright: part({ passed: 1, errors: 1 }, [failure]), schemathesis: SWEEP })).toEqual({
    project: 'p', sha: 'abc', passed: false, counts: { passed: 4, failed: 1, errors: 1, skipped: 0 },
    failures: [failure, SWEEP_FAILURE], setup_error: null,
  });
});

test('merge passes only if every part passed', () => {
  const schemathesis = part({ passed: 1 });
  expect(merge('p', 'abc', { playwright: PLAYWRIGHT }).passed).toBe(true);
  expect(merge('p', 'abc', { playwright: PLAYWRIGHT, schemathesis }).passed).toBe(true);
  // A part can fail without a counted failure (for example Playwright timed out the whole run).
  expect(merge('p', 'abc', { playwright: { ...PLAYWRIGHT, passed: false }, schemathesis }).passed).toBe(false);
});

test('merge reports setup errors and missing parts', () => {
  expect(merge('p', 'abc', { playwright: part({}, [], 'install failed'), schemathesis: null })).toEqual(
    build('p', 'abc', {}, [], 'install failed\nschemathesis stopped before it wrote its result'));
});

test('write keeps the file format: key order, two spaces, unescaped text and a final newline', ({}, testInfo) => {
  const out = testInfo.outputPath('new', 'qa-result.json');
  write(out, build('p', 'abc', { passed: 1, failed: 1 }, [{ test: 'a › b', message: 'é\n"😀"\u0001' }], null));
  expect(readFileSync(out, 'utf-8')).toBe(`{
  "project": "p",
  "sha": "abc",
  "passed": false,
  "counts": {
    "passed": 1,
    "failed": 1,
    "errors": 0,
    "skipped": 0
  },
  "failures": [
    {
      "test": "a › b",
      "message": "é\\n\\"😀\\"\\u0001"
    }
  ],
  "setup_error": null
}
`);
});

function mergeCommand(...args: string[]) {
  return spawnSync(process.execPath, [join(__dirname, 'merge-result.ts'), '--project', 'p', '--sha', 'abc', ...args],
    { encoding: 'utf-8' });
}

test('the merge command writes only a setup error', ({}, testInfo) => {
  const out = testInfo.outputPath('qa-result.json');
  expect(mergeCommand('--out', out, '--setup-error', 'could not check out').status).toBe(0);
  expect(read(out)).toEqual(build('p', 'abc', {}, [], 'could not check out'));
});

test('the merge command reads parts, and an unreadable one counts as missing', ({}, testInfo) => {
  const [out, sweep, playwright] = ['qa-result.json', 'sweep.json', 'playwright.json'].map((f) => testInfo.outputPath(f));
  write(sweep, SWEEP);
  writeFileSync(playwright, 'not json');
  expect(mergeCommand('--out', out, '--part', `playwright=${playwright}`, '--part', `schemathesis=${sweep}`).status).toBe(0);
  expect(read(out)).toEqual(merge('p', 'abc', { playwright: null, schemathesis: SWEEP }));
});

test('the merge command needs either parts or a setup error', ({}, testInfo) => {
  const out = testInfo.outputPath('qa-result.json');
  for (const args of [[], ['--setup-error', 'x', '--part', 'a=b'], ['--part', 'no-path']]) {
    expect(mergeCommand('--out', out, ...args).status).not.toBe(0);
  }
  expect(read(out)).toBeNull();
});
