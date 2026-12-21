/**
 * Issues form a tree (job 20, issue #19): parent_id, depth 8, no cycles, no open issue under a closed one.
 *
 * Checked over HTTP and the MCP endpoint, together with the rules issues had before (linked jobs, projects).
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, error, exactJson, json, mcpError, mcpJson, newIssue, newJob, newProject, tools, unique } from './api';

let api: APIRequestContext;
let project: string;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });
test.beforeEach(async () => { project = await newProject(api); });

const make = (parent?: number, extra: object = {}) =>
  newIssue(api, [project], { ...extra, ...(parent === undefined ? {} : { parent_id: parent }) });

/** n issues, each the child of the one before; the first is top-level. */
async function chain(n: number): Promise<number[]> {
  const ids = [await make()];
  while (ids.length < n) ids.push(await make(ids.at(-1)));
  return ids;
}

const patch = (id: number, data: object) => api.patch(`/issues/${id}`, exactJson(data));
const move = (id: number, parent: unknown) => patch(id, { parent_id: parent });
const close = (id: number, reason = 'done') => api.post(`/issues/${id}/close`, { data: { reason } });
const reopen = (id: number) => api.post(`/issues/${id}/reopen`);
const detail = async (id: number) => json(await api.get(`/issues/${id}`), 200);
const parentOf = async (id: number) => (await detail(id)).parent_id;

const idsOf = (items: any[]): number[] => items.map(i => i.id);

async function list(params: Record<string, string | number>): Promise<any[]> {
  return (await json(await api.get('/issues', { params }), 200)).contents;
}

test.describe('structure and moves', () => {
  test('moving a subtree keeps its shape and updates both parents', async () => {
    const a = await make();
    const b = await make();
    const x = await make(a);
    const y = await make(x);
    expect((await json(await move(x, b), 200)).parent_id).toBe(b);
    expect((await detail(a)).children).toEqual([]);
    expect(idsOf((await detail(b)).children)).toEqual([x]);
    expect(await parentOf(y), 'the grandchild stays under its own parent').toBe(x);
  });

  test('moving under a sibling or a cousin is not a cycle', async () => {
    const root = await make();
    const a = await make(root);
    const b = await make(root);
    const b1 = await make(b);
    await json(await move(a, b1), 200);
    expect((await move(b, a)).status(), 'b1 under b, a under b1: a cycle').not.toBe(200);
    expect(await parentOf(b)).toBe(root);
  });

  test('a refused PATCH changes nothing else in it', async () => {
    const a = await make();
    const b = await make(a);
    expect(await error(await patch(a, { title: 'New title', parent_id: b }))).toEqual([400, 'ISSUE_CYCLE']);
    expect(await detail(a)).toMatchObject({ title: 'I', parent_id: null });
  });

  test('the depth counts the deepest branch of the moved subtree', async () => {
    const top = await chain(4); // levels 1..4
    const x = await make(); // x with a shallow and a deep branch: height 5
    await make(x);
    let tail = x;
    for (let i = 0; i < 4; i++) tail = await make(tail);
    expect(await error(await move(x, top[3]))).toEqual([400, 'ISSUE_TOO_DEEP']); // 4 + 5 = 9
    expect(await parentOf(x)).toBeNull();
    await json(await move(x, top[2]), 200); // 3 + 5 = 8
  });

  test('a full-depth tree moved up frees room below', async () => {
    const ids = await chain(8);
    const last = ids[7];
    const data = { project_ids: [project], title: 'I', body: 'B', parent_id: last };
    expect(await error(await api.post('/issues', { data }))).toEqual([400, 'ISSUE_TOO_DEEP']);
    await json(await move(ids[4], null), 200);
    expect(await make(last)).toBeTruthy(); // the last one is now level 4
  });

  test('an unknown parent on PATCH is not found', async () => {
    const a = await make();
    for (const missing of [999_999_999, 0, -1, 2n ** 63n, 2n ** 64n]) {
      expect(await error(await move(a, missing)), String(missing)).toEqual([404, 'ISSUE_NOT_FOUND']);
    }
    expect(await parentOf(a)).toBeNull();
  });

  for (const value of ['x', [1], { id: 1 }, 1.5]) {
    test(`a parent_id of the wrong type is 400: ${JSON.stringify(value)}`, async () => {
      const a = await make();
      const data = { project_ids: [project], title: 'I', body: 'B', parent_id: value };
      await json(await api.post('/issues', { data }), 400);
      await json(await move(a, value), 400);
      expect(await parentOf(a)).toBeNull();
    });
  }

  test('a parent and a child of different projects', async () => {
    const other = await newProject(api);
    const a = await make();
    const b = await newIssue(api, [other], { parent_id: a });
    expect(await parentOf(b)).toBe(a);
    expect(idsOf(await list({ project_id: other, parent_id: a }))).toEqual([b]);
  });
});

test.describe('opening and closing', () => {
  test('closing bottom-up, then reopening top-down', async () => {
    const [a, b, c] = await chain(3);
    for (const id of [a, b]) expect(await error(await close(id, 'dropped'))).toEqual([409, 'ISSUE_HAS_OPEN_CHILD']);
    for (const id of [c, b, a]) await json(await close(id), 200);
    for (const id of [c, b]) expect(await error(await reopen(id))).toEqual([409, 'ISSUE_PARENT_CLOSED']);
    for (const id of [a, b, c]) await json(await reopen(id), 200);
  });

  test('a closed child does not block closing its parent', async () => {
    const a = await make();
    const b = await make(a);
    const c = await make(a);
    await close(b);
    expect(await error(await close(a))).toEqual([409, 'ISSUE_HAS_OPEN_CHILD']);
    await close(c, 'dropped');
    await json(await close(a), 200);
  });

  test('a closed issue may move under a closed parent, but an open one may not', async () => {
    const p = await make();
    const x = await make();
    const y = await make();
    await close(p);
    await close(x);
    await json(await move(x, p), 200);
    expect(await error(await move(y, p))).toEqual([409, 'ISSUE_PARENT_CLOSED']);
    expect(await parentOf(y)).toBeNull();
  });

  test('detaching lets an issue under a closed parent reopen', async () => {
    const p = await make();
    const x = await make(p);
    await close(x);
    await close(p);
    await json(await move(x, null), 200);
    await json(await reopen(x), 200);
  });

  test('an active job still blocks closing, and children do not hide it', async () => {
    const a = await make();
    await newJob(api, project, { issue_id: a });
    expect(await error(await close(a))).toEqual([409, 'ISSUE_HAS_ACTIVE_JOB']);
    const b = await make(a);
    await json(await close(b), 200);
    expect(await error(await close(a))).toEqual([409, 'ISSUE_HAS_ACTIVE_JOB']);
  });

  test('closing a parent while a child is created never leaves an open child', async () => {
    for (let i = 0; i < 5; i++) {
      const p = await make();
      const [closed, created] = await Promise.all([
        close(p), api.post('/issues', { data: { project_ids: [project], title: 'I', body: 'B', parent_id: p } })]);
      expect(closed.status()).not.toBe(500);
      expect(created.status()).not.toBe(500);
      expect(closed.status() === 200 && created.status() === 201, 'an open child under a closed parent').toBe(false);
    }
  });

  test('two crossing moves at once never make a cycle', async () => {
    for (let i = 0; i < 5; i++) {
      const a = await make();
      const b = await make();
      const answers = await Promise.all([move(a, b), move(b, a)]);
      expect(answers.map(r => r.status()).sort()).toEqual([200, 400]);
      await detail(a);
      await detail(b);
    }
  });
});

test.describe('queries', () => {
  test('the list filters combine with the old ones', async () => {
    const p = await make();
    const openChild = await make(p, { title: 'Needle open' });
    const closedChild = await make(p, { title: 'Needle closed' });
    await close(closedChild);
    expect(idsOf(await list({ parent_id: p, state: 'open' }))).toEqual([openChild]);
    expect(idsOf(await list({ parent_id: p, q: 'needle closed' }))).toEqual([closedChild]);
    expect(idsOf(await list({ project_id: project, top_level: 'true' }))).toEqual([p]);
    expect(await list({ parent_id: p, top_level: 'true' })).toEqual([]);
    expect(idsOf(await list({ parent_id: p, size: 1, page: 2 })), 'newest first, one per page').toEqual([openChild]);
  });

  test('the list without the new filters still lists children', async () => {
    const p = await make();
    const c = await make(p);
    const issues = await list({ project_id: project });
    expect(idsOf(issues)).toEqual([c, p]);
    for (const issue of issues) expect(issue).toHaveProperty('parent_id');
  });

  for (const query of ['parent_id=x', 'top_level=maybe', 'parent_id=1.5']) {
    test(`the bad list filter ${query} is 400`, async () => {
      await json(await api.get(`/issues?${query}`), 400);
    });
  }

  for (const value of [0, -1, 2n ** 63n, 2n ** 64n]) {
    test(`listing the children of the missing or unstorable id ${value} is empty`, async () => {
      expect(await list({ parent_id: String(value) })).toEqual([]);
    });
  }

  test('the detail lists only direct children with id, title and state', async () => {
    const a = await make();
    const b = await make(a, { title: 'Child' });
    await make(b, { title: 'Grandchild' });
    const closed = await make(a, { title: 'Closed' });
    await close(closed, 'dropped');
    const { children } = await detail(a);
    expect(children.map((c: any) => Object.keys(c).sort())).toEqual(Array(2).fill(['id', 'state', 'title']));
    expect(children.map((c: any) => [c.title, c.state])).toEqual([['Child', 'open'], ['Closed', 'closed']]);
  });

  test('every issue response has parent_id', async () => {
    const a = await make();
    const data = { project_ids: [project], title: 'I', body: 'B', parent_id: a };
    const b = await json(await api.post('/issues', { data }), 201);
    expect(b.parent_id).toBe(a);
    for (const send of [() => patch(b.id, { title: 'T2' }), () => close(b.id), () => reopen(b.id)]) {
      expect((await json(await send(), 200)).parent_id).toBe(a);
    }
  });

  test('a PATCH without parent_id keeps the parent', async () => {
    const a = await make();
    const b = await make(a);
    expect((await json(await patch(b, { title: 'Renamed', project_ids: [project] }), 200)).parent_id).toBe(a);
    expect((await json(await patch(b, {}), 200)).parent_id).toBe(a);
  });

  test('null is still refused for the other fields', async () => {
    const a = await make();
    for (const field of ['title', 'body', 'project_ids']) {
      expect((await patch(a, { [field]: null })).status(), field).toBe(400);
    }
  });
});

test.describe('MCP', () => {
  test('the tree over MCP', async () => {
    const a = (await mcpJson(api, 'create_issue', { project_ids: [project], title: 'A', body: 'B' })).id;
    const created = await mcpJson(api, 'create_issue', { project_ids: [project], title: 'B', body: 'B', parent_id: a });
    expect(created.parent_id).toBe(a);
    const b = created.id;
    expect((await mcpJson(api, 'get_issue', { issue_id: a })).children).toEqual([{ id: b, title: 'B', state: 'open' }]);
    expect(idsOf((await mcpJson(api, 'list_issues', { parent_id: a })).contents)).toEqual([b]);
    expect(idsOf((await mcpJson(api, 'list_issues', { project_id: project, top_level: true })).contents)).toEqual([a]);
    // MCP errors carry the message, not the code
    expect(await mcpError(api, 'update_issue', { issue_id: a, parent_id: b })).toContain('part of it');
    expect(await mcpError(api, 'close_issue', { issue_id: a, reason: 'done' })).toContain('is open');
    expect((await mcpJson(api, 'update_issue', { issue_id: b, parent_id: null })).parent_id).toBeNull();
    expect(await parentOf(b)).toBeNull();
  });

  test('the MCP tool schemas offer parent_id and top_level', async () => {
    const list = await tools(api);
    for (const [name, property] of [['create_issue', 'parent_id'], ['update_issue', 'parent_id'],
                                    ['list_issues', 'parent_id'], ['list_issues', 'top_level']]) {
      expect(Object.keys(list[name].inputSchema.properties), name).toContain(property);
    }
  });
});

test.describe('security', () => {
  test('without a token the tree is neither read nor changed', async () => {
    const a = await make();
    const b = await make();
    const anonymous = await client(null);
    try {
      await json(await anonymous.get(`/issues/${a}`), 401);
      await json(await anonymous.get('/issues', { params: { parent_id: a } }), 401);
      await json(await anonymous.patch(`/issues/${b}`, { data: { parent_id: a } }), 401);
      const data = { project_ids: [project], title: 'I', body: 'B', parent_id: a };
      await json(await anonymous.post('/issues', { data }), 401);
    } finally {
      await anonymous.dispose();
    }
    expect(await parentOf(b)).toBeNull();
    expect((await detail(a)).children).toEqual([]);
  });

  test('a read token cannot move issues', async () => {
    const { token } = await json(await api.post('/auth/tokens', { data: { name: unique('ro'), scope: 'read' } }), 201);
    const a = await make();
    const b = await make();
    const reader = await client(token);
    try {
      await json(await reader.get(`/issues/${a}`), 200);
      await json(await reader.patch(`/issues/${b}`, { data: { parent_id: a } }), 403);
    } finally {
      await reader.dispose();
    }
    expect(await parentOf(b)).toBeNull();
  });
});
