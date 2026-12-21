/**
 * Statistics per day, week or month (job 21, issue #15): GET /stats and the MCP tool get_stats.
 *
 * Checked over HTTP against the server's real clock: the bucket layout in Europe/Madrid, jobs registered now landing in
 * the current bucket, the project filter, totals, errors, scopes, and that the change left job_results and the other
 * tools as they were. Sessions never start here, so usage, staging minutes and releases stay zero.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, error, json, mcpError, mcpJson, newJob, newProject, scoped, tools } from './api';

const COUNT = { day: 30, week: 12, month: 12 };
const UNITS = ['day', 'week', 'month'] as const;
type Unit = (typeof UNITS)[number];
const USAGE = ['cache_read_tokens', 'cache_write_tokens', 'cost_usd', 'input_tokens', 'output_tokens'];

let api: APIRequestContext;
let project: string;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });
test.beforeEach(async () => { project = await newProject(api); });

async function register(projectId: string, count = 1): Promise<void> {
  for (let n = 0; n < count; n += 1) await newJob(api, projectId);
}

async function stats(unit: Unit, projectId?: string): Promise<any> {
  const params = { unit, ...(projectId !== undefined && { project_id: projectId }) };
  return json(await api.get('/stats', { params }), 200);
}

/** Today's date in Madrid, YYYY-MM-DD. */
const madridToday = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Madrid' }).format(new Date());

/** The first days of the unit's periods, oldest first, ending with the one of `today`. */
function expectedStarts(unit: Unit, today: string): string[] {
  const [year, month, day] = today.split('-').map(Number);
  const weekday = (new Date(today).getUTCDay() + 6) % 7; // Monday is 0
  return Array.from({ length: COUNT[unit] }, (_, i) => {
    const back = COUNT[unit] - 1 - i;
    const start = {
      day: () => Date.UTC(year, month - 1, day - back),
      week: () => Date.UTC(year, month - 1, day - weekday - 7 * back),
      month: () => Date.UTC(year, month - 1 - back, 1),
    }[unit]();
    return new Date(start).toISOString().slice(0, 10);
  });
}

/** Every number of a bucket or of totals, by path. */
function numbers(part: any): Record<string, number> {
  const groups = { jobs: part.jobs, minutes: part.minutes,
                   'usage.implement': part.usage.implement, 'usage.qa': part.usage.qa };
  return Object.fromEntries(Object.entries(groups).flatMap(([name, group]) =>
    Object.entries<number>(group).map(([key, value]) => [`${name}.${key}`, value])));
}

const keys = (value: object) => Object.keys(value).sort();

test.describe('layout', () => {
  for (const unit of UNITS) {
    test(`${unit} buckets are the recent Madrid periods, oldest first, ending now`, async () => {
      const before = madridToday();
      const result = await stats(unit, project);
      const after = madridToday();
      const starts = result.buckets.map((b: any) => b.start);
      expect([expectedStarts(unit, before), expectedStarts(unit, after)]).toContainEqual(starts);
      expect(starts).toHaveLength(COUNT[unit]);
      expect(starts).toEqual([...new Set(starts)].sort());
      expect([result.unit, result.project_id, result.timezone]).toEqual([unit, project, 'Europe/Madrid']);
    });

    test(`a project without jobs has every ${unit} bucket with zeros`, async () => {
      const result = await stats(unit, project);
      for (const part of [...result.buckets, result.totals]) {
        expect(keys(part)).toEqual(expect.arrayContaining(['jobs', 'minutes', 'usage']));
        expect(keys(part.jobs)).toEqual(['registered', 'released']);
        expect(keys(part.minutes)).toEqual(['attacking', 'total', 'waiting', 'working']);
        expect(keys(part.usage)).toEqual(['implement', 'qa']);
        for (const usage of Object.values<object>(part.usage)) expect(keys(usage)).toEqual(USAGE);
        expect(new Set(Object.values(numbers(part))), JSON.stringify(part)).toEqual(new Set([0]));
      }
    });
  }
});

test.describe('attribution and filter', () => {
  for (const unit of UNITS) {
    test(`jobs registered now are in the current ${unit} bucket of their project only`, async () => {
      const other = await newProject(api);
      await register(project, 3);
      await register(other, 2);
      const result = await stats(unit, project);
      expect(result.buckets.map((b: any) => b.jobs.registered)).toEqual([...Array(COUNT[unit] - 1).fill(0), 3]);
      expect(result.totals.jobs).toEqual({ registered: 3, released: 0 });
      expect((await stats(unit, other)).totals.jobs.registered).toBe(2);
      const everything = await stats(unit);
      expect(everything.project_id).toBeNull();
      expect(everything.totals.jobs.registered).toBeGreaterThanOrEqual(5);
    });

    test(`totals are the sum of the ${unit} buckets for all projects`, async () => {
      await register(project, 2);
      const result = await stats(unit);
      const sums: Record<string, number> = {};
      for (const bucket of result.buckets) {
        for (const [path, value] of Object.entries(numbers(bucket))) sums[path] = (sums[path] ?? 0) + value;
      }
      const totals = numbers(result.totals);
      expect(keys(sums)).toEqual(keys(totals));
      for (const path of Object.keys(totals)) {
        expect(Math.abs(sums[path] - totals[path]), `${path}: ${sums[path]}, ${totals[path]}`).toBeLessThan(1e-6);
      }
    });
  }

  test('counts stay right while jobs are registered at the same time', async () => {
    const data = { project_id: project, title: 'T', request: 'R', criteria: ['c'] };
    const [posts, gets] = await Promise.all([
      Promise.all(Array.from({ length: 6 }, () => api.post('/jobs', { data }))),
      Promise.all(Array.from({ length: 6 }, () => api.get('/stats', { params: { unit: 'day', project_id: project } }))),
    ]);
    expect(posts.map(r => r.status())).toEqual(Array(6).fill(201));
    for (const r of gets) {
      const { registered } = (await json(r, 200)).totals.jobs;
      expect(registered).toBeGreaterThanOrEqual(0);
      expect(registered).toBeLessThanOrEqual(6);
    }
    expect((await stats('day', project)).totals.jobs.registered).toBe(6);
  });

  test('asking for stats changes nothing', async () => {
    await register(project);
    const read = async () => [
      await json(await api.get('/jobs', { params: { project_id: project } }), 200),
      await json(await api.get(`/projects/${project}/results`), 200),
    ];
    const before = await read();
    for (const unit of [...UNITS, ...UNITS]) {
      await stats(unit, project);
      await stats(unit);
    }
    expect(await read()).toEqual(before);
  });
});

test.describe('errors and security', () => {
  for (const query of [{}, { unit: '' }, { unit: 'year' }, { unit: 'DAY' }, { unit: ' day' }, { unit: 'days' },
                       { project_id: 'x' }] as Record<string, string>[]) {
    test(`the missing or wrong unit of ${JSON.stringify(query)} is 400`, async () => {
      const params = 'unit' in query ? { ...query, project_id: project } : query;
      expect(await error(await api.get('/stats', { params }))).toEqual([400, 'INVALID_REQUEST']);
    });
  }

  for (const unknown of ['', `nope-${'x'.repeat(300)}`, "' OR 1=1 --", '%', '_', '프로젝트 🚀', '../projects']) {
    test(`the unknown project "${unknown.slice(0, 20)}" is 404 and shows nothing`, async () => {
      await register(project);
      const r = await api.get('/stats', { params: { unit: 'week', project_id: unknown } });
      expect(await error(r)).toEqual([404, 'PROJECT_NOT_FOUND']);
      expect(await r.text()).not.toContain('buckets');
    });
  }

  test('a wrong unit is reported before or instead of an unknown project', async () => {
    const r = await api.get('/stats', { params: { unit: 'year', project_id: 'nope' } });
    expect([400, 404]).toContain(r.status());
  });

  test('without a token nothing is shown', async () => {
    await register(project);
    const anonymous = await client(null);
    const wrong = await client('wrong');
    try {
      for (const params of [{ unit: 'day' }, { unit: 'day', project_id: project }, { unit: 'year' }]) {
        const r = await anonymous.get('/stats', { params: params as Record<string, string> });
        expect(r.status()).toBe(401);
        expect(await r.text()).not.toContain('buckets');
      }
      await json(await wrong.get('/stats', { params: { unit: 'day' } }), 401);
    } finally {
      await anonymous.dispose();
      await wrong.dispose();
    }
  });

  test('a read token sees stats but still cannot write', async () => {
    const reader = await scoped(api, 'read');
    try {
      await json(await reader.get('/stats', { params: { unit: 'month', project_id: project } }), 200);
      await json(await reader.get('/stats', { params: { unit: 'month' } }), 200);
      const data = { project_id: project, title: 'T', request: 'R', criteria: ['c'] };
      expect(await error(await reader.post('/jobs', { data }))).toEqual([403, 'FORBIDDEN']);
    } finally {
      await reader.dispose();
    }
    expect((await stats('day', project)).totals.jobs.registered).toBe(0);
  });
});

test.describe('MCP and the rest', () => {
  test('get_stats is a read-only tool, and the old tools remain', async () => {
    const list = await tools(api);
    expect(Object.keys(list)).toEqual(expect.arrayContaining([
      'list_projects', 'register_job', 'search_jobs', 'get_job', 'job_results', 'record_usage', 'create_issue',
      'get_issue', 'get_stats']));
    expect(list.get_stats.annotations.readOnlyHint).toBe(true);
    expect(list.get_stats.inputSchema.required).toEqual(['unit']);
    expect(keys(list.get_stats.inputSchema.properties)).toEqual(['project_id', 'unit']);
    expect(list.job_results.annotations.readOnlyHint).toBe(true);
  });

  for (const unit of UNITS) {
    test(`get_stats answers like the endpoint per ${unit}`, async () => {
      await register(project, 2);
      expect(await mcpJson(api, 'get_stats', { unit, project_id: project })).toEqual(await stats(unit, project));
      const everything = await mcpJson(api, 'get_stats', { unit });
      expect(everything.project_id).toBeNull();
      expect(everything.buckets).toHaveLength(COUNT[unit]);
    });
  }

  for (const [args, says] of [
    [{ unit: 'year' }, 'unit'], [{}, 'unit'], [{ unit: null }, 'unit'],
    [{ unit: 'day', project_id: 'nope' }, 'project nope not found'],
    [{ unit: 'day', other: 1 }, 'other'],
  ] as const) {
    test(`get_stats explains the mistake in ${JSON.stringify(args)}`, async () => {
      expect(await mcpError(api, 'get_stats', args)).toContain(says);
    });
  }

  // The minutes of job_results were moved into a function the statistics share; their values must not change.
  test('job_results still measure a job that has not started', async () => {
    await register(project);
    const rows = await json(await api.get(`/projects/${project}/results`), 200);
    expect(rows).toHaveLength(1);
    const [row] = rows;
    expect(row.minutes).toEqual({ waiting: null, working: null, attacking: null, total: null });
    expect(row.state).toBe('queued');
    expect(row.usage.implement.sessions).toBe(0);
    expect(row.usage.implement).toHaveProperty('unmeasured');
    expect(await mcpJson(api, 'job_results', { project_id: project })).toEqual(rows);
  });
});
