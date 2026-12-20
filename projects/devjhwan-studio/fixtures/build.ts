/** Small builders of MAO records: each fills the fields a test does not care about. */

import type { Bucket, Issue, IssueDetail, Job, JobDetail, JobEvent, Page, Project, Revision, RevisionSummary, Run, Stats, Usage } from './types';

/** A fixed time `minutes` before 2026-12-18 12:00 UTC, so every run shows the same data. */
export const at = (minutes = 0) => new Date(Date.UTC(2026, 11, 18, 12) - minutes * 60_000).toISOString();

export const project = (fields: Partial<Project> & Pick<Project, 'id'>): Project => ({
  name: fields.id,
  repo: `devjhwan/${fields.id}`,
  description: '',
  qa: false,
  ...fields,
});

export const job = (fields: Partial<Job> & Pick<Job, 'id' | 'state'>): Job => ({
  project_id: 'devjhwan-studio',
  title: `Job ${fields.id}`,
  summary: '',
  detail: '',
  release_pr: null,
  issue_id: null,
  stage: 'implement',
  updated_at: at(fields.id),
  ...fields,
});

/** The list form of a job: the fields GET /jobs has. */
export function jobOf(detail: JobDetail): Job {
  const { request, criteria, depends, revises, revised_by, created_at, runs, events, ...listed } = detail;
  return listed;
}

export const run = (fields: Partial<Run> & Pick<Run, 'id'>): Run => ({
  kind: 'implement',
  started_at: at(60),
  pr: null,
  session_url: null,
  input_tokens: null,
  output_tokens: null,
  cache_write_tokens: null,
  cache_read_tokens: null,
  cost_usd: null,
  ...fields,
});

export const event = (fields: Partial<JobEvent> & Pick<JobEvent, 'id' | 'action'>): JobEvent => ({
  item_type: 'job',
  item_id: '1',
  detail: '',
  actor: 'system',
  at: at(100 - fields.id),
  ...fields,
});

export const jobDetail = (fields: Partial<JobDetail> & Pick<JobDetail, 'id' | 'state'>): JobDetail => ({
  ...job(fields),
  request: 'Do the work.',
  criteria: ['It works'],
  depends: [],
  revises: null,
  revised_by: [],
  created_at: at(120),
  runs: [],
  events: [event({ id: 1, item_id: String(fields.id), action: 'created', actor: 'qa-token' })],
  ...fields,
});

export const issue = (fields: Partial<Issue> & Pick<Issue, 'id'>): Issue => ({
  title: `Issue ${fields.id}`,
  project_ids: ['devjhwan-studio'],
  parent_id: null,
  state: 'open',
  updated_at: at(fields.id),
  ...fields,
});

/** The list form of an issue: the fields GET /issues has. */
export function issueOf(detail: IssueDetail): Issue {
  const { body, close_reason, closed_at, created_at, events, ...listed } = detail;
  return listed;
}

export const issueDetail = (fields: Partial<IssueDetail> & Pick<IssueDetail, 'id'>): IssueDetail => ({
  ...issue(fields),
  body: '',
  close_reason: null,
  closed_at: null,
  created_at: at(300),
  events: [event({ id: 1, item_type: 'issue', item_id: String(fields.id), action: 'created', actor: 'qa-token' })],
  ...fields,
});

export const revision = (fields: Partial<Revision> & Pick<Revision, 'id'>): Revision => ({
  title: 'Issue title',
  body: '',
  actor: 'qa-token',
  at: at(50 - fields.id),
  ...fields,
});

/** The list form of a revision: GET /issues/{id}/revisions has no bodies. */
export const summaryOf = ({ body, ...summary }: Revision): RevisionSummary => summary;

/** Page `page` of MAO's list holding `items`, `size` a page. */
export function page<T>(items: T[], size: number, page = 1): Page<T> {
  const contents = items.slice((page - 1) * size, page * size);
  return {
    contents,
    page,
    size,
    content_length: contents.length,
    total_length: items.length,
    total_pages: Math.ceil(items.length / size),
  };
}

const usage = (cost_usd: number): Usage => ({
  input_tokens: 0, output_tokens: 0, cache_write_tokens: 0, cache_read_tokens: 0, cost_usd,
});

/** A project's last 12 weeks (GET /stats?unit=week), oldest first; `registered[i]` jobs registered in week i, half released. */
export function weeklyStats(projectId: string, registered: number[]): Stats {
  const buckets: Bucket[] = registered.map((count, i) => ({
    start: new Date(Date.UTC(2026, 8, 28) + i * 7 * 86_400_000).toISOString().slice(0, 10),
    jobs: { registered: count, released: Math.floor(count / 2) },
    minutes: { waiting: count * 5, working: count * 20, attacking: count * 5, total: count * 30 },
    usage: { implement: usage(count * 0.5), qa: usage(count * 0.25) },
  }));
  return { unit: 'week', project_id: projectId, buckets };
}
