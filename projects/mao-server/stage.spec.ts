/**
 * The stage of a job (job 40, issue #15): every job the REST API and the MCP tools return carries `stage`, one of
 * implement, ci, qa, merge, release, done, and a caller cannot set it.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { client, json, mcpJson, newJob, newProject } from './api';

let api: APIRequestContext;
let project: string;
test.beforeAll(async () => { api = await client(); });
test.afterAll(async () => { await api.dispose(); });
test.beforeEach(async () => { project = await newProject(api); });

const newJobData = () => ({ project_id: project, title: 'T', request: 'R', criteria: ['c'] });
const stageOf = async (id: number) => (await json(await api.get(`/jobs/${id}`), 200)).stage;

test('every way a job comes back carries its stage', async () => {
  const job = await json(await api.post('/jobs', { data: newJobData() }), 201);
  expect(job.stage).toBe('implement');
  expect(await stageOf(job.id)).toBe('implement');
  const stagesIn = (page: any) => page.contents.filter((j: any) => j.id === job.id).map((j: any) => j.stage);
  expect(stagesIn(await json(await api.get('/jobs', { params: { project_id: project } }), 200))).toEqual(['implement']);
  expect((await mcpJson(api, 'get_job', { job_id: job.id })).stage).toBe('implement');
  expect(stagesIn(await mcpJson(api, 'search_jobs', { project_id: project }))).toEqual(['implement']);
  expect((await mcpJson(api, 'register_job', newJobData())).stage).toBe('implement');
});

test('a stage cannot be given by a caller', async () => {
  await json(await api.post('/jobs', { data: { ...newJobData(), stage: 'done' } }), 400);
  const id = await newJob(api, project);
  await json(await api.patch(`/jobs/${id}`, { data: { request: 'R2', stage: 'done' } }), 400);
  expect(await stageOf(id)).toBe('implement');
});
