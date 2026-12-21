/**
 * Integer ids SQLite cannot store (job 17, issue #11): answered like an id that does not exist, never 500.
 *
 * Checked over HTTP and over the MCP endpoint, which takes the same ids as tool arguments.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, error, exactJson, json, mcpError, newIssue, newJob, newProject, unique } from './api';

type Id = number | bigint;

const BIG = 2n ** 63n;
const OUT: Id[] = [BIG, 2n ** 64n, 10n ** 30n, -BIG - 1n]; // outside SQLite's signed 64-bit INTEGER
const KEPT: Id[] = [0, -1, BIG - 1n]; // stored-range ids that do not exist: 404 as before
const MISSING = 999_999;
const SHA = 'a'.repeat(40);
const USAGE = { input_tokens: 1, output_tokens: 1, cache_write_tokens: 0, cache_read_tokens: 0, cost_usd: 0.1 };

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });

/** A new project with one job and one issue of it. */
async function setUp() {
  const project = await newProject(api);
  return { project, job: await newJob(api, project), issue: await newIssue(api, [project]) };
}

/** Sends a JSON body (or none); returns the status and error code. */
async function answer(method: string, path: string, body?: object): Promise<[number, string]> {
  return error(await api.fetch(path, { method, ...(body && exactJson(body)) }));
}

/** The body or arguments with `id` wherever '{id}' stands. */
function fill(value: any, id: Id): any {
  if (value === '{id}') return id;
  if (Array.isArray(value)) return value.map(v => fill(v, id));
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, fill(v, id)]));
  }
  return value;
}

const PATH_ROUTES: [string, string, object?][] = [ // method, path with {id}, body
  ['GET', '/jobs/{id}'],
  ['PATCH', '/jobs/{id}', { request: 'Other' }],
  ['POST', '/jobs/{id}/cancel'],
  ['POST', '/jobs/{id}/retry', { reason: 'again' }],
  ['POST', '/jobs/{id}/revise', { change: 'Change it', criteria: ['it changed'] }],
  ['PUT', '/jobs/{id}/issue', { issue_id: null }],
  ['POST', '/jobs/{id}/notes', { kind: 'bug', label: 'person', text: 'broke' }],
  ['POST', '/jobs/{id}/grades', { code: 'single', commit_sha: SHA, tests_commit: SHA, passed: 1, failed: 0 }],
  ['PUT', '/runs/{id}/usage', USAGE],
  ['GET', '/issues/{id}'],
  ['PATCH', '/issues/{id}', { title: 'Other' }],
  ['POST', '/issues/{id}/close', { reason: 'done' }],
  ['POST', '/issues/{id}/reopen'],
];

for (const [method, path, body] of PATH_ROUTES) {
  test(`${method} ${path}: out-of-range ids answer like a missing one`, async () => {
    const at = (id: Id) => path.replace('{id}', String(id));
    const missing = await answer(method, at(MISSING), body);
    expect(missing[0]).toBe(404);
    for (const id of [...OUT, ...KEPT]) expect(await answer(method, at(id), body), String(id)).toEqual(missing);
  });
}

test('out-of-range ids in a body answer like a missing one and store nothing', async () => {
  const lab = await setUp();
  const newJobBody = { project_id: lab.project, title: 'T', request: 'R', criteria: ['c'] };
  const cases: [string, string, object][] = [ // every body id that refers to something stored
    ['POST', '/jobs', { ...newJobBody, issue_id: '{id}' }],
    ['POST', '/jobs', { ...newJobBody, depends: ['{id}'] }],
    ['POST', '/jobs', { ...newJobBody, depends: [lab.job, '{id}'] }],
    ['PUT', `/jobs/${lab.job}/issue`, { issue_id: '{id}' }],
    ['POST', `/jobs/${lab.job}/notes`, { kind: 'verdict', label: 'real', text: 't', run_id: '{id}' }],
  ];
  const jobs = async () =>
    (await json(await api.get('/jobs', { params: { project_id: lab.project, size: 100 } }), 200)).total_length;
  const before = await jobs();
  for (const [method, path, body] of cases) {
    const where = `${method} ${path} ${JSON.stringify(body)}`;
    const missing = await answer(method, path, fill(body, MISSING));
    expect(missing[0], where).toBe(404);
    for (const id of [...OUT, ...KEPT]) {
      expect(await answer(method, path, fill(body, id)), `${where} ${id}`).toEqual(missing);
    }
  }
  expect(await jobs()).toBe(before);
  const { events } = await json(await api.get(`/jobs/${lab.job}`), 200);
  expect(events.map((e: any) => e.action)).toEqual(['queued']);
});

test('a refused out-of-range issue id keeps the existing link', async () => {
  const lab = await setUp();
  const linked = await json(await api.put(`/jobs/${lab.job}/issue`, { data: { issue_id: lab.issue } }), 200);
  expect(linked.issue_id).toBe(lab.issue);
  for (const id of OUT) {
    expect(await answer('PUT', `/jobs/${lab.job}/issue`, { issue_id: id }), String(id)).toEqual([404, 'ISSUE_NOT_FOUND']);
  }
  expect((await json(await api.get(`/jobs/${lab.job}`), 200)).issue_id).toBe(lab.issue);
  const { jobs } = await json(await api.get(`/issues/${lab.issue}`), 200);
  expect(jobs.map((j: any) => j.id)).toEqual([lab.job]);
});

test('the path is checked before an out-of-range body id', async () => {
  // A missing path id wins over an out-of-range body id, as it does over a small missing one.
  const lab = await setUp();
  expect(await answer('PUT', `/jobs/${BIG}/issue`, { issue_id: BIG })).toEqual([404, 'JOB_NOT_FOUND']);
  expect(await answer('POST', `/jobs/${MISSING}/notes`, { kind: 'verdict', label: 'real', text: 't', run_id: BIG }))
    .toEqual([404, 'JOB_NOT_FOUND']);
  expect(await answer('POST', '/jobs', { project_id: unique('qa'), title: 'T', request: 'R', criteria: ['c'],
                                         issue_id: BIG, depends: [BIG] })).toEqual([404, 'PROJECT_NOT_FOUND']);
  // Only a verdict note names a run, whatever the run id is.
  for (const id of [MISSING, BIG]) {
    expect(await answer('POST', `/jobs/${lab.job}/notes`, { kind: 'bug', label: 'person', text: 't', run_id: id }),
      String(id)).toEqual([400, 'NO_RUN']);
  }
});

test('existing ids are still found', async () => {
  const { project, job, issue } = await setUp();
  expect((await json(await api.get(`/jobs/${job}`), 200)).id).toBe(job);
  expect((await json(await api.get(`/issues/${issue}`), 200)).id).toBe(issue);
  const created = await json(await api.post('/jobs', { data: {
    project_id: project, title: 'T2', request: 'R', criteria: ['c'], depends: [job], issue_id: issue } }), 201);
  expect(created.depends).toEqual([job]);
  expect(created.issue_id).toBe(issue);
  expect((await json(await api.post(`/jobs/${created.id}/cancel`), 200)).state).toBe('cancelled');
  expect((await json(await api.patch(`/issues/${issue}`, { data: { title: 'Other' } }), 200)).title).toBe('Other');
});

for (const [name, id] of [
  ['abc', 'abc'], ['2^63 followed by x', `${BIG}x`], ['1.5', '1.5'], ['5000 nines', '9'.repeat(5000)],
]) {
  test(`the path id ${name} stays 400`, async () => {
    for (const path of [`/jobs/${id}`, `/issues/${id}`]) {
      expect(await answer('GET', path), path).toEqual([400, 'INVALID_REQUEST']);
    }
  });
}

test('MCP tools answer out-of-range ids like missing ones', async () => {
  const lab = await setUp();
  const newJobArgs = { project_id: lab.project, title: 'T', request: 'R', criteria: ['c'] };
  const calls: [string, object][] = [ // tool, arguments with {id}
    ['get_job', { job_id: '{id}' }],
    ['cancel_job', { job_id: '{id}' }],
    ['retry_job', { job_id: '{id}' }],
    ['amend_job', { job_id: '{id}', request: 'x' }],
    ['request_revision', { job_id: '{id}', change: 'c', criteria: ['c'] }],
    ['add_grade', { job_id: '{id}', code: 'single', commit_sha: SHA, tests_commit: SHA, passed: 1, failed: 0 }],
    ['record_usage', { run_id: '{id}', ...USAGE }],
    ['get_issue', { issue_id: '{id}' }],
    ['close_issue', { issue_id: '{id}', reason: 'done' }],
    ['reopen_issue', { issue_id: '{id}' }],
    ['set_job_issue', { job_id: lab.job, issue_id: '{id}' }],
    ['add_note', { job_id: lab.job, kind: 'verdict', label: 'real', text: 't', run_id: '{id}' }],
    ['register_job', { ...newJobArgs, issue_id: '{id}' }],
    ['register_job', { ...newJobArgs, depends: ['{id}'] }],
  ];
  for (const [tool, args] of calls) {
    const missing = await mcpError(api, tool, fill(args, MISSING));
    expect(missing, tool).toContain(`${MISSING} not found`);
    for (const id of OUT) {
      expect(await mcpError(api, tool, fill(args, id)), `${tool} ${id}`)
        .toBe(missing.replaceAll(String(MISSING), String(id)));
    }
  }
});

test('many out-of-range requests at once', async () => {
  const lab = await setUp();
  const ten = Array.from({ length: 10 }, (_, i) => BIG + BigInt(i));
  const answers = await Promise.all([
    ...ten.map(id => api.get(`/jobs/${id}`)),
    ...ten.map(id => api.put(`/jobs/${lab.job}/issue`, exactJson({ issue_id: id }))),
    ...Array.from({ length: 5 }, () => api.get(`/jobs/${lab.job}`)),
  ]);
  expect(answers.map(r => r.status())).toEqual([...Array(20).fill(404), ...Array(5).fill(200)]);
  await json(await api.get('/health'), 200);
});

// The path parser takes these as integers; they get the missing answer and message, like a plain 2^63.
for (const spelling of [`+${BIG}`, `${BIG}.0`, ` ${BIG}`, `${-(2n ** 64n)}`]) {
  test(`the path id "${spelling}" answers like a missing one`, async () => {
    for (const [path, code, noun] of [[`/jobs/${spelling}`, 'JOB_NOT_FOUND', 'job'],
                                      [`/issues/${spelling}`, 'ISSUE_NOT_FOUND', 'issue']]) {
      const body = await json(await api.get(path), 404);
      expect(body.error.code, path).toBe(code);
      expect(body.error.message.startsWith(`${noun} `), body.error.message).toBe(true);
      expect(body.error.message.endsWith(' not found'), body.error.message).toBe(true);
    }
  });
}
