/**
 * Refused session starts are retried (job 27, issue #20).
 *
 * The main instance has no routine token, so it never starts a session. This spec uses the instance `unreachable`
 * (project.toml): it has a routine token and ticks every second, but cannot connect to the routine API at all.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { ADMIN_TOKEN, client, json, newJob, newProject } from './api';

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(ADMIN_TOKEN, 'QA_BASE_URL_UNREACHABLE'); });
test.afterAll(async () => { await api.dispose(); });

test('an unreachable routine API is retried too', async () => {
  const id = await newJob(api, await newProject(api));
  try {
    let job: any;
    await expect.poll(async () => {
      job = await json(await api.get(`/jobs/${id}`), 200);
      return job.state === 'queued' && job.start_refused_at !== null;
    }, { message: 'the refused start', timeout: 15_000, intervals: [100] }).toBe(true);
    expect(job.detail).toMatch(/^could not reach the routine API/);
    expect(Date.parse(job.start_retry_at) - Date.parse(job.start_refused_at)).toBe(10 * 60_000);
    expect(job.runs).toEqual([]);
    expect(job.events.map((e: any) => e.action)).toEqual(['queued']);
  } finally {
    await api.post(`/jobs/${id}/cancel`);
  }
});
