/**
 * One log for projects, jobs and issues, and the title and body history of issues (job 57, issue #28).
 *
 * Events have item_type, item_id, action, detail, actor and at; the server's own changes are by `system`, and no token
 * may be named so. Issues log created, edited (revision n), parent_changed, projects_changed, closed and reopened, and
 * GET /issues/{id} mixes in some actions of its jobs. GET /issues/{id}/revisions[/{rev}] and GET /projects/{id}.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, error, json, mcpJson, newIssue, newJob, newProject, tools, unique } from './api';

const EVENT_KEYS = ['action', 'actor', 'at', 'detail', 'id', 'item_id', 'item_type'];

let api: APIRequestContext;
/** A client with a write token, and the token's name. */
let writer: APIRequestContext;
let writerName: string;
/** Two new projects. */
let a: string;
let b: string;

test.beforeAll(async () => {
  api = await client();
  const token = await newToken('write');
  writer = await client(token.token);
  writerName = token.name;
});
test.afterAll(async () => {
  await writer.dispose();
  await api.dispose();
});
test.beforeEach(async () => {
  a = await newProject(api);
  b = await newProject(api);
});

async function newToken(scope: string): Promise<{ name: string; token: string }> {
  return json(await api.post('/auth/tokens', { data: { name: unique('qa'), scope } }), 201);
}

const issueOf = (http: APIRequestContext, projects: string[], extra: object = {}) =>
  newIssue(http, projects, { title: 'T', ...extra });

const get = async (http: APIRequestContext, path: string) => json(await http.get(path), 200);
const patch = async (http: APIRequestContext, id: number, data: object) =>
  json(await http.patch(`/issues/${id}`, { data }), 200);
const eventsOf = async (http: APIRequestContext, id: number): Promise<any[]> => (await get(http, `/issues/${id}`)).events;
const revisionsOf = (http: APIRequestContext, id: number): Promise<any[]> => get(http, `/issues/${id}/revisions`);
const actions = (events: any[]) => events.map(e => [e.action, e.detail]);

test.describe('issue actions', () => {
  test('every issue action is logged with its detail and the token name', async () => {
    const parent = await issueOf(writer, [a]);
    const issue = await issueOf(writer, [a]);
    await patch(writer, issue, { title: 'T', body: 'B' }); // nothing changed
    await patch(writer, issue, { body: 'B2' });
    await patch(writer, issue, { title: 'T3', body: 'B3' });
    await patch(writer, issue, { parent_id: parent });
    await patch(writer, issue, { parent_id: null });
    await patch(writer, issue, { project_ids: [a, b] });
    await json(await writer.post(`/issues/${issue}/close`, { data: { reason: 'dropped' } }), 200);
    await json(await writer.post(`/issues/${issue}/reopen`), 200);

    const revs = await revisionsOf(writer, issue);
    expect(revs.map(r => [r.title, r.actor])).toEqual([['T', writerName], ['T', writerName], ['T3', writerName]]);
    const events = await eventsOf(writer, issue);
    for (const e of events) {
      expect(Object.keys(e).sort()).toEqual(EVENT_KEYS);
      expect(e).toMatchObject({ item_type: 'issue', item_id: String(issue), actor: writerName });
    }
    const ids = events.map(e => e.id);
    expect(ids).toEqual(ids.toSorted((x, y) => x - y));
    expect(actions(events)).toEqual([
      ['created', ''],
      ['edited', `revision ${revs[1].id}`], // one row for title and body changed together
      ['edited', `revision ${revs[2].id}`],
      ['parent_changed', `none → ${parent}`],
      ['parent_changed', `${parent} → none`],
      ['projects_changed', `${a} → ${a}, ${b}`],
      ['closed', 'dropped'],
      ['reopened', ''],
    ]);
    // each revision holds the whole title and body after its change
    const bodies = [];
    for (const r of revs) bodies.push(await get(writer, `/issues/${issue}/revisions/${r.id}`));
    expect(bodies.map(r => [r.title, r.body])).toEqual([['T', 'B'], ['T', 'B2'], ['T3', 'B3']]);
  });

  test('a patch that changes only the parent or the projects adds no revision', async () => {
    const parent = await issueOf(writer, [a, b]);
    const issue = await issueOf(writer, [a]);
    await patch(writer, issue, { title: 'T', parent_id: parent, project_ids: [b] });
    expect(await revisionsOf(writer, issue)).toHaveLength(1);
    const own = (await eventsOf(writer, issue)).filter(e => e.item_type === 'issue');
    expect(actions(own)).toEqual([['created', ''], ['parent_changed', `none → ${parent}`],
                                  ['projects_changed', `${a} → ${b}`]]);
  });

  test('refused changes log nothing and store no revision', async () => {
    const issue = await issueOf(writer, [a]);
    const child = await issueOf(writer, [a], { parent_id: issue });
    const path = `/issues/${issue}`;
    const before = [await eventsOf(writer, issue), await revisionsOf(writer, issue)];
    const refused = [
      await writer.patch(path, { data: { title: 'new', parent_id: child } }), // a cycle
      await writer.patch(path, { data: { title: 'new' }, headers: { 'If-Match': '"0000"' } }),
      await writer.patch(path, { data: { title: 'new', project_ids: ['no-such-project'] } }),
      await writer.patch(path, { data: { title: '' } }),
      await writer.post(`${path}/close`, { data: { reason: 'done' } }), // an open child
      await writer.post(`${path}/reopen`), // not closed
      await api.post(`${path}/close`, { data: { reason: 'maybe' } }),
    ];
    for (const [i, r] of refused.entries()) {
      expect(Math.floor(r.status() / 100), `change ${i}: ${r.status()} ${await r.text()}`).toBe(4);
    }
    expect([await eventsOf(writer, issue), await revisionsOf(writer, issue)]).toEqual(before);
  });

  test('concurrent edits each get their own revision', async () => {
    const issue = await issueOf(writer, [a]);
    const titles = Array.from({ length: 6 }, (_, n) => `title ${n}`);
    await Promise.all(titles.map(title => patch(writer, issue, { title })));
    const revs = await revisionsOf(writer, issue);
    const edited = (await eventsOf(writer, issue)).filter(e => e.action === 'edited').map(e => e.detail);
    expect(revs.slice(1).map(r => r.title).sort()).toEqual(titles);
    expect(edited).toEqual(revs.slice(1).map(r => `revision ${r.id}`));
    expect((await get(writer, `/issues/${issue}`)).title).toBe(revs.at(-1).title);
  });
});

test.describe('revisions', () => {
  test('the revision endpoints answer 404 for what is not this issue\'s', async () => {
    const issue = await issueOf(api, [a]);
    const other = await issueOf(api, [a]);
    const rev = (await revisionsOf(api, issue))[0];
    expect(Object.keys(rev).sort()).toEqual(['actor', 'at', 'id', 'title']);
    const otherRev = (await revisionsOf(api, other))[0].id;
    expect(await get(api, `/issues/${issue}/revisions/${rev.id}`)).toMatchObject({ title: 'T', body: 'B' });
    const big = 2n ** 63n;
    for (const path of [`/issues/${issue}/revisions/${otherRev}`, `/issues/${issue}/revisions/${big}`,
                        `/issues/${issue}/revisions/0`, `/issues/${issue}/revisions/-1`,
                        `/issues/${big}/revisions/${rev.id}`, `/issues/${big}/revisions`,
                        '/issues/999999999/revisions', `/issues/999999999/revisions/${rev.id}`,
                        `/issues/${2n ** 70n}/revisions/${2n ** 70n}`]) {
      expect(Object.keys(await json(await api.get(path), 404)), path).toEqual(['error']);
    }
    for (const path of [`/issues/${issue}/revisions/x`, `/issues/${issue}/revisions/1.5`, '/issues/x/revisions']) {
      expect((await api.get(path)).status(), path).toBe(400);
    }
  });

  test('the log and history are read with the read scope and not without a token', async () => {
    const issue = await issueOf(api, [a]);
    const rev = (await revisionsOf(api, issue))[0].id;
    const paths = [`/issues/${issue}`, `/issues/${issue}/revisions`, `/issues/${issue}/revisions/${rev}`, `/projects/${a}`];
    const reader = await client((await newToken('read')).token);
    const anonymous = await client(null);
    try {
      for (const path of paths) expect((await reader.get(path)).status(), path).toBe(200);
      await json(await reader.patch(`/issues/${issue}`, { data: { title: 'by a reader' } }), 403);
      for (const path of paths) expect((await anonymous.get(path)).status(), path).toBe(401);
    } finally {
      await reader.dispose();
      await anonymous.dispose();
    }
    expect(await revisionsOf(api, issue)).toHaveLength(1);
  });
});

test.describe('projects, jobs and the system name', () => {
  test('a project has its events, and is otherwise as listed', async () => {
    await get(api, '/projects');
    await json(await api.patch(`/projects/${a}`, { data: { description: 'd' } }), 200);
    const got = await api.get(`/projects/${a}`);
    const { events, ...project } = await json(got, 200);
    expect(got.headers().etag).toBeTruthy();
    for (const e of events) {
      expect(Object.keys(e).sort()).toEqual(EVENT_KEYS);
      expect(e).toMatchObject({ item_type: 'project', item_id: a });
    }
    expect(actions(events)).toEqual([['created', ''], ['updated', '{"description": "d"}']]);
    expect(project).toEqual((await get(api, '/projects')).find((p: any) => p.id === a));
    expect((await api.get(`/projects/${unique('none')}`)).status()).toBe(404);
  });

  for (const name of ['system', '  system  ']) {
    test(`a token named "${name}" is refused like other bad names`, async () => {
      const bad = await error(await api.post('/auth/tokens', { data: { name: '', scope: 'read' } }));
      const refused = await error(await api.post('/auth/tokens', { data: { name, scope: 'read' } }));
      expect(refused).toEqual([400, bad[1]]);
      expect((await get(api, '/auth/tokens')).map((t: any) => t.name)).not.toContain('system');
    });
  }

  test('notes carry the token name', async () => {
    const job = await newJob(writer, a, { title: 'J' });
    const note = await json(await writer.post(`/jobs/${job}/notes`, { data: { kind: 'bug', label: 'person', text: 't' } }), 201);
    expect(note.actor).toBe(writerName);
    const { events } = await get(writer, `/jobs/${job}`);
    expect(events.map((e: any) => [e.action, e.actor, e.item_type, e.item_id])).toEqual([
      ['queued', writerName, 'job', String(job)], ['note', writerName, 'job', String(job)]]);
    for (const e of events) expect(e).not.toHaveProperty('type');
  });

  test('MCP get_issue and get_job carry the same events as REST', async () => {
    const issue = await issueOf(api, [a]);
    await patch(api, issue, { body: 'changed' });
    const job = await newJob(api, a, { title: 'J', issue_id: issue });
    expect((await mcpJson(api, 'get_issue', { issue_id: issue })).events).toEqual(await eventsOf(api, issue));
    expect((await mcpJson(api, 'get_job', { job_id: job })).events).toEqual((await get(api, `/jobs/${job}`)).events);
    const list = await tools(api);
    expect(list.get_job.description).toContain('action');
    expect(list.get_issue.description).toContain('action');
  });
});
