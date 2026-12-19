/**
 * The `test` of the /work specs. Its `work` fixture answers /api/work from the routes a test gives it
 * (page.route(), no server), and fails the test on an /api/work request it was not given and on any console error.
 */

import { expect, test as base, type Page } from '@playwright/test';
import { requestKey, type Routes } from './api';

export interface Work {
  /** Answer this test's /api/work requests from `routes`; any other /api/work request fails the test. */
  answer(routes: Routes): void;
}

export const test = base.extend<{ work: Work }>({
  work: async ({ page }, use) => {
    let routes: Routes = {};
    const unexpected: string[] = [];
    const errors: string[] = [];
    // The browser logs every failed answer as a console error; the ones a route gives on purpose are expected.
    const failedOnPurpose = new Set<string>();

    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error' && !failedOnPurpose.has(message.location().url)) errors.push(message.text());
    });
    await page.route(
      (url) => url.pathname === '/api/work' || url.pathname.startsWith('/api/work/'),
      async (route) => {
        const url = new URL(route.request().url());
        const reply = routes[requestKey(url)];
        if (!reply || route.request().method() !== 'GET') {
          unexpected.push(`${route.request().method()} ${requestKey(url)}`);
          return route.fulfill({ status: 500, json: { message: 'not expected by the test' } });
        }
        if (reply.status !== 200) failedOnPurpose.add(url.href);
        await route.fulfill(reply.status === 200 ? { json: reply.body } : { status: reply.status, json: { message: 'fixture' } });
      },
    );

    await use({ answer: (next) => void (routes = next) });

    expect(unexpected, 'unexpected /api/work requests').toEqual([]);
    expect(errors, 'console errors').toEqual([]);
  },
});

export { expect };

/** The answer a screen shows while MAO cannot be reached. */
export const COULD_NOT_REFRESH = "Couldn't refresh";

/**
 * Opens `path` and checks the screen: every text in `texts` is shown, and the page is no wider than the screen
 * (no horizontal scroll). A string matches part of an element's text, ignoring case.
 */
export async function expectScreen(page: Page, path: string, texts: (string | RegExp)[]) {
  await page.goto(path);
  for (const text of texts) await expect(page.getByText(text).filter({ visible: true }).first()).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'horizontal scroll in px').toBeLessThanOrEqual(0);
}
