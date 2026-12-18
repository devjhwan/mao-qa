/**
 * Writes the Playwright part of qa-result.json: the same schema, without project and sha.
 * qa.yml merges it with the pytest part (`python -m lib.result --part ...`).
 *
 * Each test counts once per Playwright project (phone, desktop). A failure's test is the spec file
 * (relative to the config's directory, the repository root) and the title path, starting with the Playwright project.
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, relative } from 'node:path';
import type { FullConfig, FullResult, Reporter, Suite, TestCase, TestError } from '@playwright/test/reporter';

export const MESSAGE_LIMIT = 2000;

type Failure = { test: string; message: string };

// Playwright's error messages carry terminal colors.
const ANSI = /\u001b\[[0-9;]*m/g;

function message(errors: TestError[]): string {
  const text = errors.map((e) => e.message ?? e.value ?? '').join('\n\n');
  return text.replace(ANSI, '').slice(0, MESSAGE_LIMIT);
}

export default class QaResultReporter implements Reporter {
  private root = '';
  private suite!: Suite;
  private readonly errors: Failure[] = [];

  constructor(private readonly options: { outputFile: string }) {}

  onBegin(config: FullConfig, suite: Suite): void {
    // config.rootDir is the test directory; paths are relative to the config file's directory instead.
    this.root = config.configFile ? dirname(config.configFile) : config.rootDir;
    this.suite = suite;
  }

  onError(error: TestError): void {
    const where = error.location ? relative(this.root, error.location.file) : 'playwright';
    this.errors.push({ test: where, message: message([error]) });
  }

  private testId(test: TestCase): string {
    const [, project, , ...titles] = test.titlePath();
    return [relative(this.root, test.location.file), project, ...titles].join(' › ');
  }

  onEnd(result: FullResult): void {
    const counts = { passed: 0, failed: 0, errors: this.errors.length, skipped: 0 };
    const failures: Failure[] = [];
    for (const test of this.suite.allTests()) {
      const outcome = test.outcome();
      if (outcome === 'unexpected') {
        counts.failed += 1;
        failures.push({ test: this.testId(test), message: message(test.results.at(-1)?.errors ?? []) });
      } else if (outcome === 'skipped') {
        counts.skipped += 1;
      } else {
        counts.passed += 1;
      }
    }
    const document = {
      passed: result.status === 'passed' && counts.failed === 0 && counts.errors === 0,
      counts,
      failures: [...failures, ...this.errors],
      setup_error: null,
    };
    mkdirSync(dirname(this.options.outputFile), { recursive: true });
    writeFileSync(this.options.outputFile, JSON.stringify(document, null, 2) + '\n');
  }

  printsToStdio(): boolean {
    return false;
  }
}
