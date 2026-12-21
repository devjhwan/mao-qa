/**
 * Recording that a stopped session was told to continue (job 27, issue #20): POST /jobs/{id}/resumed and the MCP tool
 * record_resume, counted in job_results as automatic.resumed.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, json, mcpError, tools } from './api';

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });

for (const id of [999_999, 0, -1, 2n ** 63n, 10n ** 30n]) {
  test(`the unknown job ${id} is 404`, async () => {
    await json(await api.post(`/jobs/${id}/resumed`), 404);
    await mcpError(api, 'record_resume', { job_id: id });
  });
}

test('the tool is listed with job_id and an optional reason', async () => {
  const schema = (await tools(api)).record_resume.inputSchema;
  expect(Object.keys(schema.properties)).toEqual(expect.arrayContaining(['job_id', 'reason']));
  expect(schema.required).toEqual(['job_id']);
});
