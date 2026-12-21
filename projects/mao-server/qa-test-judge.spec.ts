/**
 * A person judges failing QA tests (job 71, issue #25): POST /jobs/{id}/qa-test/judge and the MCP tool judge_qa_test.
 *
 * Accepting a judgement needs a job whose qa.yml check on the head of its PR failed, which only GitHub and the routine
 * can bring about; that is left to the project's unit tests. Here: every refusal a person can reach through the
 * interface, its validation and permissions, that a refusal changes nothing, and the neighbours it must not disturb
 * (retry_qa_check, job_results).
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, error, json, lab, mcp, tools, unique } from './api';

let api: APIRequestContext;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });

const judge = (http: APIRequestContext, jobId: number | string, data?: unknown) =>
  http.post(`/jobs/${jobId}/qa-test/judge`, data === undefined ? {} : { data });

const GOOD = { wrong: true, reason: 'test_divide expects 1/0 to be 0; the request says it is an error' };

/** Everything a judgement could change: the job (state, detail, events, updated_at) and its row of job_results. */
async function snapshot(project: Awaited<ReturnType<typeof lab>>, jobId: number) {
  return { job: await json(await api.get(`/jobs/${jobId}`), 200), result: await project.result(jobId) };
}

test.describe('refused states', () => {
  for (const [name, prepare] of [
    ['a queued job', async (_id: number) => {}],
    ['a cancelled job', async (id: number) => { await json(await api.post(`/jobs/${id}/cancel`), 200); }],
  ] as const) {
    test(`${name} is 409 WRONG_STATE for either judgement, and nothing changes`, async () => {
      const project = await lab(api);
      const id = await project.job();
      await prepare(id);
      const before = await snapshot(project, id);
      for (const wrong of [true, false]) {
        expect(await error(await judge(api, id, { wrong, reason: 'r' }))).toEqual([409, 'WRONG_STATE']);
        const out = await mcp(api, 'judge_qa_test', { job_id: id, wrong, reason: 'r' });
        expect(out.isError, JSON.stringify(out)).toBe(true);
      }
      const after = await snapshot(project, id);
      expect(after).toEqual(before);
      expect(after.job.events.map((e: any) => e.action)).not.toContain('qa_judged');
      expect(after.result.interventions.qa_judged).toBe(0);
    });
  }

  test('judgements sent at the same time to a job that cannot take them are all refused', async () => {
    const project = await lab(api);
    const id = await project.job();
    const before = await snapshot(project, id);
    const answers = await Promise.all(Array.from({ length: 12 }, (_, i) =>
      judge(api, id, { wrong: i % 2 === 0, reason: `reason ${i}` })));
    for (const r of answers) expect(await error(r)).toEqual([409, 'WRONG_STATE']);
    expect(await snapshot(project, id)).toEqual(before);
  });

  for (const jobId of [999_999_999, 0, -1, '9223372036854775808', '18446744073709551616']) {
    test(`a missing or impossible job ${jobId} is 404 in the API and an error in MCP`, async () => {
      expect(await error(await judge(api, jobId, GOOD))).toEqual([404, 'JOB_NOT_FOUND']);
      if (typeof jobId === 'number') {
        const out = await mcp(api, 'judge_qa_test', { job_id: jobId, ...GOOD });
        expect(out.isError).toBe(true);
        expect(out.content[0].text.toLowerCase()).toContain('not found');
      }
    });
  }
});

test.describe('the body', () => {
  const bad: [string, unknown][] = [
    ['no body', undefined],
    ['no reason', { wrong: true }],
    ['a null reason', { wrong: false, reason: null }],
    ['an empty reason', { wrong: true, reason: '' }],
    ['a reason of spaces and newlines', { wrong: false, reason: ' \n\t ' }],
    ['a reason that is not text', { wrong: true, reason: 42 }],
    ['no wrong', { reason: 'why' }],
    ['a wrong that is not a boolean', { wrong: 'maybe', reason: 'why' }],
    ['a null wrong', { wrong: null, reason: 'why' }],
    ['an unknown field', { wrong: true, reason: 'why', job_id: 1 }],
    ['a list', [GOOD]],
    ['a reason too long', { wrong: true, reason: 'x'.repeat(8001) }],
  ];
  for (const [name, body] of bad) {
    test(`${name} is 400 INVALID_REQUEST and records nothing`, async () => {
      const project = await lab(api);
      const id = await project.job();
      const before = await snapshot(project, id);
      expect(await error(await judge(api, id, body))).toEqual([400, 'INVALID_REQUEST']);
      expect(await snapshot(project, id)).toEqual(before);
    });
  }

  test('a valid body with a multi-line, unicode reason passes validation (refused only for the state)', async () => {
    const project = await lab(api);
    const id = await project.job();
    const reason = `  첫 줄 — test_divide is wrong 🙂\nsecond line\n${'y'.repeat(7000)}  `;
    expect(await error(await judge(api, id, { wrong: false, reason }))).toEqual([409, 'WRONG_STATE']);
  });

  for (const [name, args] of [
    ['no reason', { wrong: true }],
    ['an empty reason', { wrong: true, reason: '' }],
    ['no wrong', { reason: 'why' }],
    ['no job_id', { wrong: true, reason: 'why' }],
    ['an unknown argument', { wrong: true, reason: 'why', extra: 1 }],
  ] as const) {
    test(`the MCP tool refuses ${name}`, async () => {
      const project = await lab(api);
      const id = await project.job();
      const before = await snapshot(project, id);
      const out = await mcp(api, 'judge_qa_test', name === 'no job_id' ? args : { job_id: id, ...args });
      expect(out.isError, JSON.stringify(out)).toBe(true);
      expect(await snapshot(project, id)).toEqual(before);
    });
  }
});

test.describe('permissions', () => {
  test('without a token, with a wrong token or with a read token nobody can judge, as with qa-check/retry', async () => {
    const project = await lab(api);
    const id = await project.job();
    const token = (await json(await api.post('/auth/tokens', { data: { name: unique('reader'), scope: 'read' } }), 201)).token;
    const before = await snapshot(project, id);
    for (const [who, expected] of [[null, [401, 'UNAUTHORIZED']], ['wrong', [401, 'UNAUTHORIZED']],
                                   [token, [403, 'FORBIDDEN']]] as const) {
      const http = await client(who);
      try {
        expect(await error(await judge(http, id, GOOD))).toEqual(expected);
        expect(await error(await http.post(`/jobs/${id}/qa-check/retry`))).toEqual(expected);
        const r = await http.post('/mcp', { data: { jsonrpc: '2.0', id: 1, method: 'tools/call',
          params: { name: 'judge_qa_test', arguments: { job_id: id, ...GOOD } } } });
        expect(r.status()).toBe(expected[0]);
      } finally {
        await http.dispose();
      }
    }
    expect(await snapshot(project, id)).toEqual(before);
  });

  test('judge_qa_test is marked as a tool that writes', async () => {
    const list = await tools(api);
    expect(list.judge_qa_test.annotations.readOnlyHint).toBe(false);
  });
});

test.describe('MCP and the neighbours', () => {
  test('judge_qa_test is listed with job_id, wrong and reason required, and retry_qa_check remains', async () => {
    const list = await tools(api);
    const schema = list.judge_qa_test.inputSchema;
    expect(new Set(schema.required)).toEqual(new Set(['job_id', 'wrong', 'reason']));
    expect(schema.properties.wrong.type).toBe('boolean');
    expect(schema.properties.reason.minLength).toBe(1);
    expect(list.retry_qa_check).toBeTruthy();
    expect(list.retry_qa_check.inputSchema.required).toEqual(['job_id']);
  });

  test('qa-check/retry still refuses a job without an errored check, and records nothing', async () => {
    const project = await lab(api);
    const id = await project.job();
    const before = await snapshot(project, id);
    expect(await error(await api.post(`/jobs/${id}/qa-check/retry`))).toEqual([409, 'WRONG_STATE']);
    expect(await snapshot(project, id)).toEqual(before);
  });

  test('job_results counts qa_judged apart from qa_retried, in the API and in MCP', async () => {
    const project = await lab(api);
    const id = await project.job();
    const row = await project.result(id);
    expect(row.interventions).toMatchObject({ qa_judged: 0, qa_retried: 0, retried: 0, cancelled: 0 });
    const out = await mcp(api, 'job_results', { project_id: project.id });
    expect(out.isError, JSON.stringify(out)).toBeFalsy();
    const rows = JSON.parse(out.content[0].text);
    expect(rows.find((r: any) => r.id === id).interventions.qa_judged).toBe(0);
  });

  test('cancelling and retrying a job still work and are counted as before', async () => {
    const project = await lab(api);
    const id = await project.job();
    await json(await api.post(`/jobs/${id}/cancel`), 200);
    expect((await json(await api.post(`/jobs/${id}/retry`), 200)).state).toBe('queued');
    expect((await project.result(id)).interventions).toMatchObject({ retried: 1, cancelled: 1, qa_judged: 0 });
  });
});
