/**
 * qa-result.json: the outcome of one QA run, read by the MAO server.
 *
 * A QA run has a part per kind of test: Playwright (shared/reporter.ts) and the OpenAPI sweep `schemathesis`
 * (lib/sweep.py); lib/serve.py writes the part when the project cannot start. A part has the qa-result.json keys
 * passed, counts, failures and setup_error. qa.yml merges the parts with shared/merge-result.ts.
 * Node's own modules only, so a result can be written even when `npm ci` did not run.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';

export const MESSAGE_LIMIT = 2000;
const OUTCOMES = ['passed', 'failed', 'errors', 'skipped'] as const;

export type Counts = Record<(typeof OUTCOMES)[number], number>;
export type Failure = { test: string; message: string };
export type Part = { passed: boolean; counts: Counts; failures: Failure[]; setup_error: string | null };
export type Result = { project: string; sha: string } & Part;

/** The qa-result.json document. A setup error replaces every count and failure. */
export function build(project: string, sha: string, counts: Partial<Counts>, failures: Failure[],
  setupError: string | null): Result {
  const { passed = 0, failed = 0, errors = 0, skipped = 0 } = setupError === null ? counts : {};
  return {
    project,
    sha,
    passed: setupError === null && failed === 0 && errors === 0,
    counts: { passed, failed, errors, skipped },
    // The limit counts code points, so it never cuts a character such as an emoji in half.
    failures: (setupError === null ? failures : []).map(({ test, message }) => (
      { test, message: Array.from(message).slice(0, MESSAGE_LIMIT).join('') })),
    setup_error: setupError,
  };
}

/**
 * One qa-result.json from named parts (null: the part was not written). Counts are summed, failures concatenated
 * and setup errors joined; it passes only if every part passed.
 */
export function merge(project: string, sha: string, parts: Record<string, Part | null>): Result {
  const counts: Counts = { passed: 0, failed: 0, errors: 0, skipped: 0 };
  const failures: Failure[] = [];
  const setupErrors: string[] = [];
  for (const [name, part] of Object.entries(parts)) {
    if (part === null) {
      setupErrors.push(`${name} stopped before it wrote its result`);
      continue;
    }
    for (const outcome of OUTCOMES) counts[outcome] += part.counts[outcome] ?? 0;
    failures.push(...part.failures);
    if (part.setup_error !== null) setupErrors.push(part.setup_error);
  }
  const result = build(project, sha, counts, failures, setupErrors.length > 0 ? setupErrors.join('\n') : null);
  // A part can fail without a counted failure, for example when Playwright timed out the whole run.
  result.passed &&= Object.values(parts).every((part) => part?.passed);
  return result;
}

/** A written part, or null when it is missing or unreadable. */
export function read(path: string): Part | null {
  try {
    return JSON.parse(readFileSync(path, 'utf-8'));
  } catch {
    return null;
  }
}

export function write(path: string, result: Part): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(result, null, 2) + '\n');
}
