/**
 * The /api/work requests each /work screen makes, with their answers. The functions follow the site's loaders
 * (src/lib/work/load.ts): which paths and queries each screen asks for, and the page sizes.
 */

import { page, summaryOf } from './build';
import type { Issue, IssueDetail, Job, JobDetail, Project, Revision, Stats } from './types';

/** A JSON answer, or a failure: 404 (MAO has no such item) or 502 (the relay could not reach MAO). */
export type Reply = { status: 200; body: unknown } | { status: 404 | 502 };

/** The expected requests of a screen by requestKey, each with its answer. */
export type Routes = Record<string, Reply>;

/** The rows a list asks for (load.ts SIZE), what /work/jobs and /work/issues show (PAGE_SIZE) and a project's finished jobs (FINISHED_COUNT). */
const SIZE = 100;
const PAGE_SIZE = 20;
const FINISHED_COUNT = 10;
/** The job states the first screen asks for (load.ts ACTIVE_STATES). */
const ACTIVE_STATES: Job['state'][] = ['running', 'checking', 'queued', 'failed'];

/** A request as "/api/work/<path>?<query>" with the query sorted, so the order of the parameters does not matter. */
export function requestKey(url: URL): string {
  const query = new URLSearchParams([...url.searchParams].sort(([a], [b]) => a.localeCompare(b)));
  return query.size ? `${url.pathname}?${query}` : url.pathname;
}

const key = (path: string, query: Record<string, string | number> = {}) =>
  requestKey(new URL(`/api/work/${path}?${new URLSearchParams(Object.entries(query).map(([k, v]) => [k, String(v)]))}`, 'http://x'));

const ok = (body: unknown): Reply => ({ status: 200, body });

/** The first page of a list asked for `size` a page. */
const listed = <T>(path: string, query: Record<string, string>, items: T[], size = SIZE) => ({
  [key(path, { ...query, page: 1, size })]: ok(page(items, size)),
});

const inState = (jobs: Job[], state: Job['state']) => jobs.filter((job) => job.state === state);

/** Every request answers `status`: what a screen gets when MAO is down (502). */
export const failing = (routes: Routes, status: 404 | 502): Routes =>
  Object.fromEntries(Object.keys(routes).map((path) => [path, { status }]));

/** /work and /work/projects: the jobs in the active states and staged, the open issues and the projects. */
export const boardRoutes = (jobs: Job[], issues: Issue[], projects: Project[]): Routes => ({
  ...Object.assign({}, ...[...ACTIVE_STATES, 'staged' as const].map((state) => listed('jobs', { state }, inState(jobs, state)))),
  ...listed('issues', { state: 'open' }, issues.filter((issue) => issue.state === 'open')),
  [key('projects')]: ok(projects),
});

/** /work/jobs as it opens: page 1 of every job, `jobs` being MAO's whole list. */
export const jobListRoutes = (jobs: Job[], projects: Project[]): Routes => ({
  ...listed('jobs', {}, jobs, PAGE_SIZE),
  [key('projects')]: ok(projects),
});

/** /work/issues as it opens: page 1 of the open issues, `issues` being MAO's whole list of them. */
export const issueListRoutes = (issues: Issue[], projects: Project[]): Routes => ({
  ...listed('issues', { state: 'open' }, issues, PAGE_SIZE),
  [key('projects')]: ok(projects),
});

/** /work/jobs/{id}: the job (a 404 when null) and the projects. */
export const jobRoutes = (id: number, job: JobDetail | null, projects: Project[]): Routes => ({
  [key(`jobs/${id}`)]: job ? ok(job) : { status: 404 },
  [key('projects')]: ok(projects),
});

/** /work/issues/{id}: the issue (a 404 when null), its children, its jobs, the projects and its revisions. */
export const issueRoutes = (
  id: number,
  issue: IssueDetail | null,
  { children = [], jobs = [], projects, revisions = [] }: { children?: Issue[]; jobs?: Job[]; projects: Project[]; revisions?: Revision[] },
): Routes => ({
  [key(`issues/${id}`)]: issue ? ok(issue) : { status: 404 },
  ...listed('issues', { parent_id: String(id) }, children),
  ...listed('jobs', { issue_id: String(id) }, jobs),
  [key('projects')]: ok(projects),
  [key(`issues/${id}/revisions`)]: issue ? ok(revisions.map(summaryOf)) : { status: 404 },
});

/** /work/issues/{id}/revisions/{rev}: the issue's revisions (oldest first), then `rev` and the one before it when `rev` is one of them. */
export function revisionRoutes(id: number, revisions: Revision[], rev: number): Routes {
  const base = `issues/${id}/revisions`;
  const i = revisions.findIndex((revision) => revision.id === rev);
  const shown = i < 0 ? [] : i === 0 ? [revisions[0]] : [revisions[i - 1], revisions[i]];
  return {
    [key(base)]: ok(revisions.map(summaryOf)),
    ...Object.fromEntries(shown.map((revision) => [key(`${base}/${revision.id}`), ok(revision)])),
  };
}

/**
 * /work/projects/{id}: the projects, every project's jobs in the active states, and the project's staged jobs,
 * open issues, newest released and cancelled jobs and its last 12 weeks of stats (a 502 when `stats` is null).
 * `jobs` and `issues` are the project's.
 */
export const projectRoutes = (id: string, projects: Project[], jobs: Job[], issues: Issue[], stats: Stats | null): Routes => ({
  [key('projects')]: ok(projects),
  ...Object.assign({}, ...ACTIVE_STATES.map((state) => listed('jobs', { state }, inState(jobs, state)))),
  ...listed('jobs', { state: 'staged', project_id: id }, inState(jobs, 'staged')),
  ...listed('issues', { state: 'open', project_id: id }, issues.filter((issue) => issue.state === 'open')),
  ...Object.assign(
    {},
    ...(['released', 'cancelled'] as const).map((state) =>
      listed('jobs', { state, project_id: id }, inState(jobs, state), FINISHED_COUNT),
    ),
  ),
  [key('stats', { unit: 'week', project_id: id })]: stats ? ok(stats) : { status: 502 },
});
