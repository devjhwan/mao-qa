/**
 * A person re-runs a qa.yml check that ended in an error (job 19, issue #13): retry_qa_check,
 * POST /jobs/{id}/qa-check/retry.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, json, mcpError } from './api';

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });

for (const id of [999_999_999, 0, -1, 2n ** 63n, 2n ** 64n, -(2n ** 63n) - 1n]) {
  test(`the missing or impossible job ${id} is 404`, async () => {
    await json(await api.post(`/jobs/${id}/qa-check/retry`), 404);
    expect((await mcpError(api, 'retry_qa_check', { job_id: id })).toLowerCase()).toContain('not found');
  });
}
