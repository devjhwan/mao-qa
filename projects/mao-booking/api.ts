/**
 * HTTP helpers for mao-booking's Playwright specs. The project is an API with no screens: specs call it with
 * Playwright's request context. The admin token and user id are the ones project.toml gives the tests.
 *
 * An instance keeps one database and one test clock, so tests that change them must not run beside each other: specs
 * here run only in the desktop project (`apiOnly`), a file's tests run one after another (fullyParallel is off), and
 * tests of the main instance, which several files use, hold the lock `MAIN_INSTANCE`.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, request, test, type APIRequestContext, type APIResponse, type TestInfo } from '@playwright/test';

const toml = readFileSync(join(__dirname, 'project.toml'), 'utf8');
export const ADMIN_TOKEN = /^Authorization\s*=\s*"Bearer ([^"]+)"/m.exec(toml)![1];
export const USER_ID = /^X-User-Id\s*=\s*"([^"]+)"/m.exec(toml)![1];

/** The Playwright test lock of the main instance (QA_BASE_URL). */
export const MAIN_INSTANCE = 'mao-booking main instance';

/**
 * A request context with the admin token and the user id, or with no headers at all. `urlVariable` names the instance:
 * QA_BASE_URL is the main one, QA_BASE_URL_DEMO the one in demo mode (project.toml [instances.demo]).
 */
export function client(auth = true, urlVariable = 'QA_BASE_URL'): Promise<APIRequestContext> {
  return request.newContext({
    baseURL: process.env[urlVariable],
    extraHTTPHeaders: auth ? { Authorization: `Bearer ${ADMIN_TOKEN}`, 'X-User-Id': USER_ID } : {},
  });
}

export async function json(r: APIResponse, status: number): Promise<any> {
  expect(r.status(), `${r.url()}: ${await r.text()}`).toBe(status);
  return r.json();
}

/** Every spec of this project changes the shared database and clock: run them once, in the desktop project. */
export function apiOnly(): void {
  test.beforeEach(async ({}, testInfo: TestInfo) => {
    test.skip(testInfo.project.name === 'phone', 'API only: the shared database and clock allow one run at a time');
  });
}

/** Empties the database (default settings) and fixes the clock at `now`, local time of the facility. */
export async function fresh(api: APIRequestContext, now: string): Promise<void> {
  await json(await api.post('/test/reset'), 200);
  await setNow(api, now);
}

export async function setNow(api: APIRequestContext, now: string): Promise<void> {
  await json(await api.put('/test/clock', { data: { now } }), 200);
}

export async function addResource(api: APIRequestContext, id: string, name: string): Promise<void> {
  await json(await api.post('/resources', { data: { id, name } }), 201);
}

/** Changes some settings, keeping the rest. */
export async function patchSettings(api: APIRequestContext, changes: object): Promise<void> {
  const settings = await json(await api.get('/settings'), 200);
  await json(await api.put('/settings', { data: { ...settings, ...changes } }), 200);
}

export function book(api: APIRequestContext, resourceId: string, start: string, end: string): Promise<APIResponse> {
  return api.post('/bookings', { data: { resource_id: resourceId, start, end } });
}
