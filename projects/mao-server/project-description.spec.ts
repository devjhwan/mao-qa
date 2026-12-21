/**
 * A description for projects (job 35).
 *
 * `description` is optional plain text of at most 500 characters, line breaks kept, "" by default and for projects that
 * existed before. POST /projects and PATCH /projects/{id} set it (admin only, PATCH keeps If-Match), GET /projects and
 * MCP list_projects return it. Checked over HTTP and MCP: unusual text kept exactly, refused values changing nothing,
 * scopes, If-Match and concurrent writers.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, error, json, mcpJson, newIssue, newJob, scoped, tag, unique } from './api';

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });

/** The body that registers a new project. */
function projectData(extra: object = {}) {
  const id = unique('qa');
  return { id, name: 'QA', repo: `me/${id}`, routine_id: 'trig_1', ...extra };
}

/** A new project as POST /projects returns it. */
async function create(extra: object = {}): Promise<any> {
  return json(await api.post('/projects', { data: projectData(extra) }), 201);
}

const patch = (id: string, data: object, headers: Record<string, string> = {}) =>
  api.patch(`/projects/${id}`, { data, headers });

/** The project as GET /projects lists it. */
async function listed(id: string, http = api): Promise<any> {
  return (await json(await http.get('/projects'), 200)).find((p: any) => p.id === id);
}

/** The project's description in MCP list_projects. */
async function mcpDescription(id: string): Promise<string> {
  return (await mcpJson(api, 'list_projects', {})).find((p: any) => p.id === id).description;
}

// Text that must come back exactly as given: line breaks of every kind, edge spaces, non-ASCII at the limit.
const KEPT = {
  'a line break': '\r\n',
  'edge spaces': '  leading and trailing  \n\n',
  'line breaks of every kind': 'a\rb\r\nc\nd\u2028e\u2029f\tg',
  '500 Hangul syllables': '가'.repeat(500),
  '500 emoji': '\u{1f680}'.repeat(500),
  '250 accented letters': '\u00e9'.repeat(250),
  'HTML and quotes': `<b>not html</b> & 'quotes' "too"`,
  'SQL': "'; DROP TABLE projects; --",
};
for (const [name, text] of Object.entries(KEPT)) {
  test(`${name}: kept exactly on create, patch, list and MCP`, async () => {
    const project = await create({ description: text });
    expect(project.description).toBe(text);
    expect((await listed(project.id)).description).toBe(text);
    expect(await mcpDescription(project.id)).toBe(text);
    const other = await create();
    expect((await json(await patch(other.id, { description: text }), 200)).description).toBe(text);
    expect(await listed(other.id)).toEqual({ ...other, description: text });
  });
}

// Generated once by Hypothesis (text of at most 500 characters).
const GENERATED = [
  '', '\u{cf9a5}\u0007\u0090', 'V\u000e\u00cfT\u{1f0e5}\u{9ae82}W', 'E\u00e2\u{3466c}', '\u00ac\u00b9$', 'a',
  ']\u008e\u00ff', '\u{5be6c}\u00a5', '\u00e50\u{405ba}V', '\u0095\u{166ed}',
  'b^\u0080\u00d3\u001f\u009e\u{524db}\u{7ab46}~!\u0081\u95bf\u001a`\u{7f5ec}\u00ae\u001a\u{c3d1d}\u{92a27}\\',
  '\u{73038}', '\u00f39\u00e5\u0093',
  '\u00ba\u00ba)\u0006\u00d7t\u00f2n\u{87ea6}\u{2b4ca}\u0095a\u00c2\u0009TS\u00c7\u00ac\u0087\u3307\u0082\u00c1',
  '\u00c7\u0013\u0009', '\u0004', 'else', '\u00a8\u00ec', '.A\u0082\u00014\u0004M3\u00ed', 'N',
  '\u00b0\u{c74b3}\u0086\u{ed971}\u00a1\u{c4bae}0\u00eb\u00984', 'l3\u0091>\u0087\u0013', '\u{e131c}',
  '\u0088\u{1c217}\u0015', 'Xg\u{50772}\u000d\u00b4o\u00d5\u00e1H\u00f1\u0014',
];
test('any text up to 500 characters round-trips', async () => {
  for (const text of GENERATED) {
    const project = await create({ description: text });
    expect(project.description).toBe(text);
    expect((await listed(project.id)).description).toBe(text);
  }
});

const REFUSED: [string, unknown][] = [
  ...[null, 1, 1.5, true, [], ['a'], {}, { a: 'b' }].map((v): [string, unknown] => [JSON.stringify(v), v]),
  ['501 letters', 'x'.repeat(501)], ['501 Hangul syllables', '가'.repeat(501)], ['501 emoji', '\u{1f680}'.repeat(501)],
];
for (const [name, value] of REFUSED) {
  test(`${name} is refused and changes nothing`, async () => {
    const data = projectData({ description: value });
    expect(await error(await api.post('/projects', { data }))).toEqual([400, 'INVALID_REQUEST']);
    expect(await listed(data.id)).toBeUndefined();

    const project = await create({ description: 'before' });
    expect(await error(await patch(project.id, { description: value, name: 'Changed' }))).toEqual([400, 'INVALID_REQUEST']);
    expect(await listed(project.id)).toEqual(project);
  });
}

test('a patch refused for another field leaves the description', async () => {
  const project = await create({ description: 'kept' });
  for (const bad of [{ name: '' }, { checks: [] }, { routine_id: 'nope' }, { unknown: 1 }]) {
    expect((await patch(project.id, { description: 'changed', ...bad })).status(), JSON.stringify(bad)).toBe(400);
  }
  expect(await listed(project.id)).toEqual(project);
});

test('other fields and repeated patches keep or replace it', async () => {
  const project = await create({ description: 'one\ntwo' });
  const others = { name: 'Renamed', qa: false, checks: ['a'] };
  expect((await json(await patch(project.id, others), 200)).description).toBe('one\ntwo');
  for (const description of ['three', 'three', '', '']) { // the same value twice, then cleared twice
    expect((await json(await patch(project.id, { description }), 200)).description).toBe(description);
  }
  expect((await json(await patch(project.id, {}), 200)).description).toBe('');
  expect(await listed(project.id)).toEqual({ ...project, ...others, description: '' });
});

test('a duplicate project with a description is refused and the first kept', async () => {
  const { id, name, repo, routine_id } = await create({ description: 'first' });
  await json(await api.post('/projects', { data: { id, name, repo, routine_id, description: 'second' } }), 409);
  expect((await listed(id)).description).toBe('first');
});

test('only admin sets it, and every token reads it', async () => {
  const { id } = await create({ description: 'secret?' });
  for (const scope of ['read', 'write']) {
    const other = await scoped(api, scope);
    try {
      const description = `by ${scope}`;
      await json(await other.patch(`/projects/${id}`, { data: { description } }), 403);
      await json(await other.post('/projects', { data: projectData({ description }) }), 403);
      expect((await listed(id, other)).description).toBe('secret?');
    } finally {
      await other.dispose();
    }
  }
  const anonymous = await client(null);
  try {
    await json(await anonymous.get('/projects'), 401);
    await json(await anonymous.patch(`/projects/${id}`, { data: { description: 'x' } }), 401);
  } finally {
    await anonymous.dispose();
  }
  expect((await listed(id)).description).toBe('secret?');
});

test('If-Match covers the description', async () => {
  const { id } = await create({ description: 'v1' });
  const current = async () => ({ 'If-Match': tag(JSON.stringify(await listed(id))) });
  const old = await current();
  await json(await patch(id, { description: 'v2' }, old), 200);
  await json(await patch(id, { description: 'v3' }, old), 412);
  expect((await listed(id)).description).toBe('v2');
  expect((await json(await patch(id, { description: 'v3' }, await current()), 200)).description).toBe('v3');
});

test('concurrent patches leave one of the values', async () => {
  const target = await create();
  const values = Array.from({ length: 20 }, (_, i) => `value ${i}\nline`);
  const answers = await Promise.all(values.map(description => patch(target.id, { description })));
  expect(answers.map(r => r.status())).toEqual(Array(20).fill(200));
  const final = await listed(target.id);
  expect(values).toContain(final.description);
  expect(final).toEqual({ ...target, description: final.description });
  expect(await mcpDescription(target.id)).toBe(final.description);
});

test('jobs and issues still work for a project with a description', async () => {
  const { id } = await create({ description: 'line\nline' });
  await newJob(api, id);
  await newIssue(api, [id]);
  await json(await api.get(`/projects/${id}/results`), 200);
});
