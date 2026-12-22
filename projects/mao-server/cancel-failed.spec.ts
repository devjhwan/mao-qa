/**
 * Cancelling a failed job (job 31): POST /jobs/{id}/cancel and the MCP tool cancel_job accept a failed job too, and
 * job_results' interventions.cancelled still counts cancellations of work a person stopped.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, json, lab, tools } from './api';

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });

test('the MCP description says failed jobs can be cancelled', async () => {
  expect((await tools(api)).cancel_job.description.toLowerCase()).toContain('failed');
});

test('cancelling work in progress (a queued job) is still counted', async () => {
  const project = await lab(api);
  const id = await project.job();
  await json(await api.post(`/jobs/${id}/cancel`), 200);
  const row = await project.result(id);
  expect([row.interventions.cancelled, row.failed]).toEqual([1, 0]);
});
