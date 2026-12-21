/**
 * The shapes /api/work answers with, as devjhwan-studio reads them (its src/lib/work/board.ts, load.ts and stats.ts).
 * Copied, not imported: QA never imports the project's code. Keep them in step with the site's types.
 */

export interface Job {
  id: number;
  project_id: string;
  title: string;
  summary?: string;
  state: 'queued' | 'running' | 'checking' | 'staged' | 'released' | 'failed' | 'cancelled';
  detail: string;
  release_pr: number | null;
  issue_id: number | null;
  stage: 'implement' | 'ci' | 'qa' | 'merge' | 'release' | 'done';
  updated_at: string;
  /** Jobs that must be staged or released before this one starts. GET /jobs lists it too; the fixtures leave it out unless a test sets it. */
  depends?: number[];
}

export interface Issue {
  id: number;
  title: string;
  project_ids: string[];
  parent_id: number | null;
  state: 'open' | 'closed';
  updated_at: string;
}

export interface Project {
  id: string;
  name: string;
  repo: string;
  description: string;
  qa: boolean;
}

export interface Run {
  id: number;
  kind: string;
  started_at: string;
  pr: number | null;
  session_url: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_write_tokens: number | null;
  cache_read_tokens: number | null;
  cost_usd: number | null;
}

/** One line of a job's or an issue's history; `actor` is "system" for MAO's own changes. */
export interface JobEvent {
  id: number;
  item_type: 'project' | 'job' | 'issue';
  item_id: string;
  action: string;
  detail: string;
  actor: string;
  at: string;
}

/** GET /jobs/{id}. */
export interface JobDetail extends Job {
  request: string;
  criteria: string[];
  depends: number[];
  revises: number | null;
  revised_by: number[];
  created_at: string;
  runs: Run[];
  events: JobEvent[];
}

/** GET /issues/{id}. */
export interface IssueDetail extends Issue {
  body: string;
  close_reason: 'done' | 'dropped' | null;
  closed_at: string | null;
  created_at: string;
  events: JobEvent[];
}

/** GET /issues/{id}/revisions lists these, oldest first. */
export interface RevisionSummary {
  id: number;
  title: string;
  actor: string;
  at: string;
}

/** GET /issues/{id}/revisions/{rev}. */
export interface Revision extends RevisionSummary {
  body: string;
}

/** One page of GET /jobs or /issues. */
export interface Page<T> {
  contents: T[];
  page: number;
  size: number;
  content_length: number;
  total_length: number;
  total_pages: number;
}

export interface Usage {
  input_tokens: number;
  output_tokens: number;
  cache_write_tokens: number;
  cache_read_tokens: number;
  cost_usd: number;
}

/** One day, week or month of GET /stats; `start` is its first day, YYYY-MM-DD. */
export interface Bucket {
  start: string;
  jobs: { registered: number; released: number };
  minutes: { waiting: number; working: number; attacking: number; total: number };
  usage: { implement: Usage; qa: Usage };
}

export interface Stats {
  unit: 'day' | 'week' | 'month';
  project_id: string | null;
  buckets: Bucket[];
}
