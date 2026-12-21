/**
 * GET /jobs and MCP search_jobs filter by issue_id (job 36).
 *
 * Checked over HTTP and the MCP endpoint, together with the features that link jobs to issues
 * (register with issue_id, PUT /jobs/{id}/issue, set_job_issue, GET /issues/{id}, child issues).
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, json, mcpError, mcpJson, newIssue, newJob, newProject, raw, tools } from './api';

const PAGE_FIELDS = ['page', 'size', 'content_length', 'total_length', 'total_pages'];

let project: string;
let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });
test.beforeEach(async () => { project = await newProject(api); });

const issue = (extra: object = {}) => newIssue(api, [project], extra);
const job = (issueId?: number) => newJob(api, project, issueId === undefined ? {} : { issue_id: issueId });

const idsOf = (page: any): number[] => page.contents.map((j: any) => j.id);

async function ids(params: Record<string, string | number>): Promise<number[]> {
  return idsOf(await json(await api.get('/jobs', { params: { size: 100, ...params } }), 200));
}

test('the filter agrees with the issue details', async () => {
  const one = await issue();
  const two = await issue();
  const linked = [await job(one), await job(two), await job(one)];
  await job();
  for (const issueId of [one, two]) {
    const listed = await ids({ issue_id: issueId });
    const details = (await json(await api.get(`/issues/${issueId}`), 200)).jobs.map((j: any) => j.id);
    expect(listed.toSorted((a, b) => a - b)).toEqual(details);
    expect(listed).toEqual(listed.toSorted((a, b) => b - a));
  }
  expect(await ids({ project_id: project })).toEqual(expect.arrayContaining(linked));
});

test('the filter follows linking and unlinking', async () => {
  const one = await issue();
  const two = await issue();
  const a = await job(one);
  const b = await job();
  await json(await api.put(`/jobs/${b}/issue`, { data: { issue_id: one } }), 200);
  expect(await ids({ issue_id: one })).toEqual([b, a]);
  await mcpJson(api, 'set_job_issue', { job_id: a, issue_id: two });
  expect(await ids({ issue_id: one })).toEqual([b]);
  expect(await ids({ issue_id: two })).toEqual([a]);
  await json(await api.put(`/jobs/${b}/issue`, { data: { issue_id: null } }), 200);
  expect(await ids({ issue_id: one })).toEqual([]);
  expect(await ids({ project_id: project }), 'unlinked jobs are still listed without the filter').toContain(b);
});

test('only direct links count, not child issues', async () => {
  const parent = await issue();
  const child = await issue({ parent_id: parent });
  const a = await job(parent);
  const b = await job(child);
  expect(await ids({ issue_id: parent })).toEqual([a]);
  expect(await ids({ issue_id: child })).toEqual([b]);
});

test('a closed issue still lists its jobs', async () => {
  const one = await issue();
  const a = await job(one);
  await json(await api.post(`/jobs/${a}/cancel`), 200);
  await json(await api.post(`/issues/${one}/close`, { data: { reason: 'done' } }), 200);
  expect(await ids({ issue_id: one })).toEqual([a]);
});

test('an empty page has the page fields', async () => {
  const body = await json(await api.get('/jobs', { params: { issue_id: String(2n ** 62n) } }), 200);
  expect(body.contents).toEqual([]);
  expect(Object.keys(body)).toEqual(expect.arrayContaining(PAGE_FIELDS));
  expect(body.total_length).toBe(0);
});

for (const query of ['issue_id=+1', 'issue_id=%201', 'issue_id=1e0', 'issue_id=0x1', 'issue_id=null', 'issue_id',
                     'issue_id=%D9%A1']) {
  test(`the odd spelling ${query} is refused like a bad page`, async () => {
    const jobs = await json(await api.get(`/jobs?${query}`), 400);
    const badPage = await json(await api.get(`/jobs?${query.replace('issue_id', 'page')}`), 400);
    expect(jobs.error.code).toBe(badPage.error.code);
    expect(jobs.error.message).toContain('issue_id');
  });
}

test('without a token nobody can list by issue', async () => {
  await job(await issue());
  const anonymous = await client(null);
  try {
    const r = await anonymous.get('/jobs', { params: { issue_id: 1 } });
    expect(r.status()).toBe(401);
    expect(await r.text()).not.toContain('contents');
  } finally {
    await anonymous.dispose();
  }
});

test('a filtered list has its own ETag', async () => {
  const one = await issue();
  await job(one);
  const params = { issue_id: one };
  const headers = { 'If-None-Match': (await api.get('/jobs', { params })).headers().etag };
  expect((await api.get('/jobs', { params, headers })).status()).toBe(304);
  await job(one);
  expect((await api.get('/jobs', { params, headers })).status()).toBe(200);
});

test('MCP search_jobs agrees with HTTP', async () => {
  const one = await issue();
  const a = await job(one);
  const b = await job(one);
  await job();
  for (const value of [one, String(one)]) {
    expect(idsOf(await mcpJson(api, 'search_jobs', { issue_id: value, project_id: project }))).toEqual([b, a]);
  }
  const second = await mcpJson(api, 'search_jobs', { issue_id: one, size: 1, page: 2 });
  expect(idsOf(second)).toEqual([a]);
  expect(second.total_pages).toBe(2);
  for (const out of [2n ** 63n, -(2n ** 63n) - 1n, 10n ** 30n]) {
    expect((await mcpJson(api, 'search_jobs', { issue_id: out })).contents, String(out)).toEqual([]);
  }
  expect(idsOf(await mcpJson(api, 'search_jobs', { issue_id: null, project_id: project }))).toContain(b);
});

for (const [name, value] of [
  ['true', true], ['1.0', raw('1.0')], ['1.5', 1.5], ['[1]', [1]], ['{"id": 1}', { id: 1 }], ['an empty string', ''],
] as const) {
  test(`MCP search_jobs refuses ${name} as issue_id`, async () => {
    expect(await mcpError(api, 'search_jobs', { issue_id: value })).toContain('issue_id');
  });
}

test('the MCP tool describes issue_id', async () => {
  const prop = (await tools(api)).search_jobs.inputSchema.properties.issue_id;
  expect(prop.anyOf ?? [prop]).toContainEqual({ type: 'integer' });
});
