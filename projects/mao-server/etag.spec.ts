/**
 * ETag / 304 on every GET and optional If-Match on every PATCH (job 22, issue #15; W/ in If-Match, job 28).
 *
 * Checked over HTTP and the MCP endpoint: the ETag is the quoted SHA-256 of the body, If-None-Match gives 304, every
 * PATCH (issues, jobs, projects) refuses a stale If-Match with 412 and changes nothing, MCP get_issue/get_job carry the
 * same etag and update_issue/amend_job take if_match. Also: concurrent writers with the same If-Match, a refused change
 * leaving the ETag valid, scopes, and that requests without the headers behave as before.
 */
import { createHash } from 'node:crypto';
import { expect, test, type APIRequestContext } from '@playwright/test';
import { ADMIN_TOKEN, client, error, json, mcp, mcpError, mcpJson, newIssue, newJob, newProject, tools, unique } from './api';

let api: APIRequestContext;
let project: string;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });
test.beforeEach(async () => { project = await newProject(api); });

const issueOf = (extra: object = {}) => newIssue(api, [project], extra);
const get = async (path: string) => json(await api.get(path), 200);
const tag = (data: Buffer | string) => `"${createHash('sha256').update(data).digest('hex')}"`;
const ifMatch = (etag: string) => ({ 'If-Match': etag });

async function etagOf(path: string, http = api): Promise<string> {
  const r = await http.get(path);
  await json(r, 200);
  return r.headers().etag;
}

/** A client with a new token of the scope. */
async function scoped(scope: string): Promise<APIRequestContext> {
  return client((await json(await api.post('/auth/tokens', { data: { name: unique('t'), scope } }), 201)).token);
}

test.describe('GET: ETag and 304', () => {
  // The lists of the whole server must stay the same between two requests: on an instance of its own, one run at a time.
  test('every GET has a strong body-hash ETag, and 304 on a match', { lock: 'mao-server quiet instance' }, async () => {
    const quiet = await client(ADMIN_TOKEN, 'QA_BASE_URL_QUIET');
    try {
      const id = await newProject(quiet);
      const issue = await newIssue(quiet, [id]);
      const job = await newJob(quiet, id, { issue_id: issue });
      for (const path of ['/health', '/projects', '/issues', `/issues/${issue}`, '/jobs', `/jobs/${job}`,
                          `/projects/${id}/results`, '/stats?unit=day', '/auth/tokens']) {
        const r = await quiet.get(path);
        expect(r.status(), path).toBe(200);
        const { etag } = r.headers();
        expect(etag, path).toBe(tag(await r.body())); // quoted, without W/
        const again = await quiet.get(path, { headers: { 'If-None-Match': etag } });
        expect(again.status(), path).toBe(304);
        expect((await again.body()).length, path).toBe(0);
        expect(again.headers().etag, path).toBe(etag);
        const other = await quiet.get(path, { headers: { 'If-None-Match': '"not-it"' } });
        expect(other.status(), path).toBe(200);
        expect((await other.body()).length, path).toBeGreaterThan(0);
      }
    } finally {
      await quiet.dispose();
    }
  });

  test('If-None-Match takes lists, * and the weak form', async () => {
    const path = `/issues/${await issueOf()}`;
    const etag = await etagOf(path);
    for (const header of [`"x", ${etag}`, `W/${etag}`, '*']) {
      expect((await api.get(path, { headers: { 'If-None-Match': header } })).status(), header).toBe(304);
    }
    expect((await api.get(path, { headers: { 'If-None-Match': etag.replaceAll('"', '') } })).status()).toBe(200);
  });

  test('errors are never 304', async () => {
    const headers = { 'If-None-Match': '*' };
    expect((await json(await api.get('/issues/999999999', { headers }), 404)).error).toBeTruthy();
    const anonymous = await client(null);
    try {
      const r = await anonymous.get(`/issues/${await issueOf()}`, { headers });
      expect(r.status()).toBe(401);
      expect(await r.text()).not.toContain('title');
    } finally {
      await anonymous.dispose();
    }
  });

  test('the ETag follows the body and the linked items', async () => {
    const issue = await issueOf();
    const path = `/issues/${issue}`;
    const job = await newJob(api, project, { issue_id: issue });
    const before = await etagOf(path);
    expect(await etagOf(path), 'repeat: same').toBe(before);
    await json(await api.post(`/jobs/${job}/cancel`, { data: { reason: 'qa' } }), 200);
    const linked = await etagOf(path);
    expect(linked, "the linked job's state is in the issue's detail").not.toBe(before);
    await json(await api.patch(path, { data: { body: 'B2' } }), 200);
    expect([before, linked]).not.toContain(await etagOf(path));
  });
});

/** For each PATCH: its path, the current ETag, two different changes of a field, and how to read the field back. */
async function patches() {
  const issue = `/issues/${await issueOf()}`;
  const job = `/jobs/${await newJob(api, project)}`;
  const listed = async () => (await get('/projects')).find((p: any) => p.id === project);
  const bodyTag = async (path: string) => tag(await (await api.get(path)).body());
  const change = (field: string) => ({ first: { [field]: 'one' }, second: { [field]: 'two' } });
  return [
    { path: issue, current: () => bodyTag(issue), ...change('body'), read: async () => (await get(issue)).body },
    { path: job, current: () => bodyTag(job), ...change('request'), read: async () => (await get(job)).request },
    { path: `/projects/${project}`, current: async () => tag(JSON.stringify(await listed())), ...change('name'),
      read: async () => (await listed()).name },
  ];
}

test.describe('PATCH: If-Match', () => {
  test('a match, a mismatch, a stale and no If-Match on every PATCH', async () => {
    for (const { path, current, first, second, read } of await patches()) {
      const etag = await current();
      const original = await read();
      const patch = (data: object, header?: string) => api.patch(path, { data, headers: header ? ifMatch(header) : {} });
      expect(await error(await patch(first, '"not-it"')), path).toEqual([412, 'PRECONDITION_FAILED']);
      expect(await read()).toBe(original);
      expect(await current()).toBe(etag);
      await json(await patch(first, 'W/"not-it"'), 412);
      await json(await patch(first, etag), 200);
      expect(await read()).toBe('one');
      await json(await patch(second, etag), 412);
      expect(await read()).toBe('one');
      await json(await patch(second, `"x", ${await current()}`), 200);
      await json(await patch(first, '*'), 200);
      await json(await patch(second), 200); // no header: as before
      expect(await read()).toBe('two');
    }
  });

  test('If-Match on a missing item is 404', async () => {
    for (const [path, data] of [['/issues/999999999', { body: 'x' }], ['/jobs/999999999', { request: 'x' }],
                                [`/projects/${unique('none')}`, { name: 'x' }]] as const) {
      expect((await api.patch(path, { data, headers: ifMatch('*') })).status(), path).toBe(404);
    }
  });

  test('a refused change leaves the ETag valid', async () => {
    const issue = await issueOf();
    let headers = ifMatch(await etagOf(`/issues/${issue}`));
    await json(await api.patch(`/issues/${issue}`, { data: { parent_id: issue }, headers }), 400);
    await json(await api.patch(`/issues/${issue}`, { data: { title: 'ok' }, headers }), 200);

    const job = await newJob(api, project);
    await json(await api.post(`/jobs/${job}/cancel`, { data: { reason: 'qa' } }), 200);
    headers = ifMatch(await etagOf(`/jobs/${job}`));
    await json(await api.patch(`/jobs/${job}`, { data: { request: 'x' }, headers }), 409);
    await json(await api.patch(`/jobs/${job}`, { data: { request: 'x' }, headers: ifMatch('"no"') }), 412);
    expect((await get(`/jobs/${job}`)).request).toBe('R');
  });

  test('unicode bodies hash the same for GET and If-Match', async () => {
    const path = `/issues/${await issueOf({ title: '제목 🎉 \u2028', body: '본문 é \u0000x' })}`;
    await json(await api.patch(path, { data: { body: 'ok' }, headers: ifMatch(await etagOf(path)) }), 200);
  });

  test('concurrent PATCHes with the same If-Match let exactly one through', async () => {
    const path = `/issues/${await issueOf()}`;
    const headers = ifMatch(await etagOf(path));
    const answers = await Promise.all(Array.from({ length: 8 }, (_, n) =>
      api.patch(path, { data: { body: `v${n}` }, headers })));
    expect(answers.map(r => r.status()).sort()).toEqual([200, ...Array(7).fill(412)]);
    const winner = await answers.find(r => r.status() === 200)!.json();
    expect((await get(path)).body).toBe(winner.body);
  });
});

/** For issues and jobs: the MCP tools that read and update a new one, its id argument, a field, and its HTTP path. */
async function mcpItems() {
  const issue = await issueOf();
  const job = await newJob(api, project);
  return [
    { read: 'get_issue', update: 'update_issue', id: { issue_id: issue }, field: 'body', path: `/issues/${issue}` },
    { read: 'get_job', update: 'amend_job', id: { job_id: job }, field: 'request', path: `/jobs/${job}` },
  ];
}

test.describe('MCP', () => {
  test('MCP reads carry the HTTP ETag, and updates take if_match', async () => {
    for (const { read, update, id, field, path } of await mcpItems()) {
      const { etag } = await mcpJson(api, read, id);
      expect(etag, read).toBe(await etagOf(path));
      expect(await mcpError(api, update, { ...id, [field]: 'stale', if_match: '"not-it"' })).toContain('If-Match');
      expect((await get(path))[field]).not.toBe('stale');
      expect((await mcpJson(api, update, { ...id, [field]: 'new', if_match: etag }))[field]).toBe('new');
      await mcpError(api, update, { ...id, [field]: 'again', if_match: etag });
      expect((await mcpJson(api, update, { ...id, [field]: 'free' }))[field]).toBe('free'); // no if_match: as before
      expect((await mcpJson(api, update, { ...id, [field]: 'null', if_match: null }))[field]).toBe('null');
      const now = await etagOf(path);
      expect((await mcpJson(api, read, id)).etag).toBe(now);
      expect(now).not.toBe(etag);
    }
  });

  test('tools/list shows if_match only on the update tools', async () => {
    const list = await tools(api);
    for (const name of ['update_issue', 'amend_job']) {
      expect(Object.keys(list[name].inputSchema.properties), name).toContain('if_match');
    }
    for (const name of ['get_issue', 'register_job']) {
      expect(Object.keys(list[name].inputSchema.properties), name).not.toContain('if_match');
    }
  });

  test('concurrent MCP updates with the same if_match let exactly one through', async () => {
    const issue = await issueOf();
    const { etag } = await mcpJson(api, 'get_issue', { issue_id: issue });
    const answers = await Promise.all(Array.from({ length: 6 }, (_, n) =>
      mcp(api, 'update_issue', { issue_id: issue, body: `m${n}`, if_match: etag })));
    expect(answers.filter(out => !out.isError), JSON.stringify(answers)).toHaveLength(1);
  });
});

test('a matching If-Match does not widen scopes', async () => {
  const path = `/issues/${await issueOf()}`;
  const reader = await scoped('read');
  const writer = await scoped('write');
  try {
    const etag = await etagOf(path, reader);
    expect(etag).toBe(await etagOf(path));
    expect((await reader.get(path, { headers: { 'If-None-Match': etag } })).status()).toBe(304);
    await json(await reader.patch(path, { data: { body: 'x' }, headers: ifMatch(etag) }), 403);
    await json(await writer.patch(`/projects/${project}`, { data: { name: 'x' }, headers: ifMatch('*') }), 403);
  } finally {
    await reader.dispose();
    await writer.dispose();
  }
  expect((await get(path)).body).toBe('B');
});

// Proxies such as Cloudflare hand clients W/"<hash>".
test.describe('If-Match ignores W/ (job 28)', () => {
  test('the weak form of the current ETag passes, and of a stale one is 412', async () => {
    for (const { path, current, first, second, read } of await patches()) {
      const stale = await current();
      const r = await api.patch(path, { data: first, headers: ifMatch(`W/${stale}`) });
      await json(r, 200);
      expect(await read()).toBe('one');
      expect(r.headers().etag ?? '', `${path}: still strong`).not.toMatch(/^W\//);
      expect(await error(await api.patch(path, { data: second, headers: ifMatch(`W/${stale}`) })), path)
        .toEqual([412, 'PRECONDITION_FAILED']);
      expect(await read()).toBe('one');
      await json(await api.patch(path, { data: second, headers: ifMatch(`W/"x", W/${await current()}`) }), 200);
      expect(await read()).toBe('two');
    }
  });

  test('the weak prefix is only stripped once and must wrap a quoted tag', async () => {
    const path = `/issues/${await issueOf()}`;
    const etag = await etagOf(path);
    const bare = etag.replaceAll('"', '');
    for (const header of [`W/W/${etag}`, `W/${bare}`, bare, 'W/', 'W/*', `X/${etag}`]) {
      expect((await api.patch(path, { data: { body: 'no' }, headers: ifMatch(header) })).status(), header).toBe(412);
    }
    expect((await get(path)).body).toBe('B');
    expect(await etagOf(path)).toBe(etag);
  });

  test('GETs still send strong ETags after writes with a weak If-Match', async () => {
    const path = `/issues/${await issueOf()}`;
    await json(await api.patch(path, { data: { body: 'w' }, headers: ifMatch(`W/${await etagOf(path)}`) }), 200);
    const etag = await etagOf(path);
    expect(etag).toMatch(/^"/);
    expect((await api.get(path, { headers: { 'If-None-Match': `W/${etag}` } })).status()).toBe(304);
  });

  test('concurrent PATCHes with the same weak If-Match let exactly one through', async () => {
    const path = `/issues/${await issueOf()}`;
    const headers = ifMatch(`W/${await etagOf(path)}`);
    const answers = await Promise.all(Array.from({ length: 8 }, (_, n) =>
      api.patch(path, { data: { body: `v${n}` }, headers })));
    expect(answers.map(r => r.status()).sort()).toEqual([200, ...Array(7).fill(412)]);
  });

  test('MCP if_match accepts the weak form too', async () => {
    for (const { read, update, id, field } of await mcpItems()) {
      const { etag } = await mcpJson(api, read, id);
      expect((await mcpJson(api, update, { ...id, [field]: 'weak', if_match: `W/${etag}` }))[field]).toBe('weak');
      expect(await mcpError(api, update, { ...id, [field]: 'stale', if_match: `W/${etag}` })).toContain('If-Match');
    }
  });

  test('a weak If-Match does not widen scopes', async () => {
    const path = `/issues/${await issueOf()}`;
    const reader = await scoped('read');
    try {
      await json(await reader.patch(path, { data: { body: 'x' }, headers: ifMatch(`W/${await etagOf(path, reader)}`) }), 403);
    } finally {
      await reader.dispose();
    }
    expect((await get(path)).body).toBe('B');
  });
});
