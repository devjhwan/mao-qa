/** The data of the states the specs show: jobs in every state, issues, projects, revisions and long text. */

import { at, event, issue, issueDetail, job, jobDetail, jobOf, project, revision, run, weeklyStats } from './build';
import type { Issue, Job, JobDetail, JobEvent } from './types';

export const STUDIO = project({
  id: 'devjhwan-studio',
  description: 'The personal site and its work screens.',
  qa: true,
});
export const LAB = project({ id: 'mao-lab', description: 'A small API for trying MAO.' });
export const PROJECTS = [STUDIO, LAB];

/** devjhwan-studio's last 12 weeks, for its project page's Jobs chart. */
export const STUDIO_STATS = weeklyStats(STUDIO.id, [0, 2, 5, 1, 0, 3, 8, 4, 2, 6, 1, 3]);

/** A title of 300 characters without a space, which the layout must wrap rather than scroll. */
export const NO_SPACES = 'Unbroken' + 'x'.repeat(292);

/** A long Markdown text with headings, a wide table and a code block. */
export const LONG_MARKDOWN = [
  '## Background',
  '',
  'The relay answers every request from MAO. '.repeat(8),
  '',
  '| Path | Query | Answer | Notes |',
  '| --- | --- | --- | --- |',
  ...Array.from({ length: 6 }, (_, i) => `| /api/work/jobs/${i} | state=running&page=${i}&size=100 | 200 with the job's whole detail | row ${i} of the table |`),
  '',
  '```ts',
  "const response = await fetch('/api/work/jobs?state=running&page=1&size=100', { headers: { 'if-none-match': etag } });",
  'if (response.status === 304) return cached;',
  '```',
  '',
  ...Array.from({ length: 12 }, (_, i) => `- Step ${i + 1}: check the screen again.`),
].join('\n');

/** One job in each state MAO has, with the detail MAO gives it there. */
const JOB_STATES = {
  queued: jobDetail({ id: 101, state: 'queued', title: 'Queued job: add the footer links' }),
  startRefused: jobDetail({
    id: 102,
    state: 'queued',
    title: 'Waiting job: start refused with 429',
    detail: 'routine API answered 429: {"type":"error","error":{"type":"rate_limit_error"}}',
  }),
  running: jobDetail({
    id: 103,
    state: 'running',
    title: 'Running job: draw the release column',
    summary: '릴리스 열을 그립니다.',
    runs: [run({ id: 1, session_url: 'https://claude.ai/code/session_qa' })],
  }),
  checkingCi: jobDetail({
    id: 104,
    state: 'checking',
    stage: 'ci',
    title: 'Checking job: CI is running',
    detail: 'test: pending',
    runs: [run({ id: 2, pr: 41, input_tokens: 1200, output_tokens: 300, cost_usd: 0.42 })],
  }),
  checkingQa: jobDetail({
    id: 105,
    state: 'checking',
    stage: 'qa',
    title: 'Checking job: QA is checking it',
    detail: 'a QA session is checking it',
    runs: [run({ id: 3, pr: 42, cost_usd: 1.5 }), run({ id: 4, kind: 'qa', cost_usd: 0.75 })],
  }),
  checkingMerge: jobDetail({
    id: 106,
    state: 'checking',
    stage: 'merge',
    title: 'Checking job: waiting for the merge',
    detail: 'GitHub refused the merge (409)',
    runs: [run({ id: 5, pr: 43 })],
  }),
  needsPerson: jobDetail({
    id: 107,
    state: 'checking',
    stage: 'ci',
    title: 'Blocked job: it needs a person',
    detail: 'needs a person to merge: changes .github/workflows/deploy.yml',
    runs: [run({ id: 6, pr: 44 })],
  }),
  staged: jobDetail({
    id: 108,
    state: 'staged',
    stage: 'release',
    title: 'Staged job: waiting for the release',
    release_pr: 31,
    runs: [run({ id: 7, pr: 45 })],
  }),
  released: jobDetail({
    id: 109,
    state: 'released',
    stage: 'done',
    title: 'Released job: the footer is out',
    release_pr: 30,
    runs: [run({ id: 8, pr: 46 })],
  }),
  failed: jobDetail({
    id: 110,
    state: 'failed',
    stage: 'ci',
    title: 'Failed job: the checks failed',
    detail: 'not ready in time: test: failure',
    runs: [run({ id: 9, pr: 47 })],
  }),
  cancelled: jobDetail({
    id: 111,
    state: 'cancelled',
    stage: 'qa',
    title: 'Cancelled job: no longer needed',
    detail: 'cancelled: the issue was dropped',
  }),
} satisfies Record<string, JobDetail>;

export type JobState = keyof typeof JOB_STATES;

/** Each job state with its job, the label and the step text a row shows, and the line its detail page shows. */
export const JOBS: Record<JobState, { job: JobDetail; label: string; step: string }> = {
  queued: { job: JOB_STATES.queued, label: 'Queued', step: 'Not started' },
  startRefused: { job: JOB_STATES.startRefused, label: 'Queued', step: 'Not started' },
  running: { job: JOB_STATES.running, label: 'In progress', step: 'Implement' },
  checkingCi: { job: JOB_STATES.checkingCi, label: 'In progress', step: 'CI' },
  checkingQa: { job: JOB_STATES.checkingQa, label: 'In progress', step: 'QA' },
  checkingMerge: { job: JOB_STATES.checkingMerge, label: 'In progress', step: 'Staged' },
  needsPerson: { job: JOB_STATES.needsPerson, label: 'Blocked', step: 'Needs you to merge' },
  staged: { job: JOB_STATES.staged, label: 'Staged', step: 'Waiting for release' },
  released: { job: JOB_STATES.released, label: 'Released', step: 'Released' },
  failed: { job: JOB_STATES.failed, label: 'Blocked', step: 'CI failed' },
  cancelled: { job: JOB_STATES.cancelled, label: 'Cancelled', step: 'Stopped at QA' },
};

/** Every job above, as GET /jobs lists them (newest first). */
export const ALL_JOBS: Job[] = Object.values(JOBS)
  .map(({ job }) => jobOf(job))
  .sort((a, b) => b.id - a.id);

/** The states the first screen shows as active jobs. */
export const ACTIVE: JobState[] = ['queued', 'startRefused', 'running', 'checkingCi', 'checkingQa', 'checkingMerge', 'needsPerson', 'failed'];

/** `count` running jobs, more than a card shows before "Show more". */
export const manyJobs = (count: number, fields: Partial<Job> = {}): Job[] =>
  Array.from({ length: count }, (_, i) => job({ id: 200 + i, state: 'running', title: `Running job ${200 + i}`, ...fields }));

/** `count` open issues. */
export const manyIssues = (count: number): Issue[] =>
  Array.from({ length: count }, (_, i) => issue({ id: 300 + i, title: `Open issue ${300 + i}` }));

/** A job whose title has no spaces. */
export const noSpacesJob = jobDetail({ id: 120, state: 'running', title: NO_SPACES, request: LONG_MARKDOWN });

/** A job with more events than its Activity shows before "Show all". */
export const busyJob = jobDetail({
  id: 121,
  state: 'checking',
  stage: 'ci',
  title: 'Busy job: many events',
  detail: 'test: pending',
  events: Array.from({ length: 14 }, (_, i) => event({ id: i + 1, item_id: '121', action: i % 2 ? 'checking' : 'ci_waiting' })),
});

// Issues. Issue 12 is the parent of 13 (open) and 14 (closed); 15 is closed and has no jobs.

/** Issue 12's Activity, oldest first: more events than it shows before "Show all", the newest ones of every kind. */
const issueEvents: JobEvent[] = [
  event({ id: 1, item_type: 'issue', item_id: '12', action: 'created', actor: 'qa-token' }),
  event({ id: 2, item_type: 'issue', item_id: '12', action: 'parent_changed', detail: 'no parent', actor: 'qa-token' }),
  ...Array.from({ length: 7 }, (_, i) =>
    event({ id: 3 + i, item_type: 'job', item_id: '103', action: i % 2 ? 'checking' : 'running', actor: 'system' }),
  ),
  event({ id: 10, item_type: 'job', item_id: '109', action: 'released', actor: 'system' }),
  event({ id: 11, item_type: 'job', item_id: '108', action: 'staged', actor: 'system' }),
  event({ id: 12, item_type: 'issue', item_id: '12', action: 'edited', detail: 'revision 2', actor: 'qa-token' }),
  event({ id: 13, item_type: 'issue', item_id: '12', action: 'edited', detail: 'revision 3', actor: 'system' }),
];

/** An open parent issue with children, linked jobs in several states, a long body and a long Activity. */
export const parentIssue = issueDetail({
  id: 12,
  title: 'Open issue: the work screens',
  project_ids: ['devjhwan-studio', 'mao-lab'],
  body: LONG_MARKDOWN,
  events: issueEvents,
});

export const children: Issue[] = [
  issue({ id: 13, parent_id: 12, title: 'Open child issue: the job page' }),
  issue({ id: 14, parent_id: 12, state: 'closed', title: 'Closed child issue: the issue page' }),
];

export const parentJobs: Job[] = (['running', 'needsPerson', 'staged', 'released', 'cancelled'] as const).map((state) => ({
  ...jobOf(JOBS[state].job),
  issue_id: 12,
}));

/** A closed issue with no jobs and no children. */
export const closedIssue = issueDetail({
  id: 15,
  title: 'Closed issue: nothing left to do',
  state: 'closed',
  close_reason: 'done',
  closed_at: at(10),
  body: 'Done in **job #109**.',
});

export const noSpacesIssue = issueDetail({ id: 16, title: NO_SPACES, parent_id: 12 });

// Revisions of issue 12, oldest first.

const sameLines = Array.from({ length: 10 }, (_, i) => `Line ${i + 1} stays the same.`);

export const REVISIONS = [
  revision({ id: 1, title: 'Open issue: work screens', body: '## First version\n\nOnly a short body.' }),
  revision({ id: 2, title: 'Open issue: the work screens', body: ['## Second version', '', ...sameLines, 'The last line.'].join('\n') }),
  revision({
    id: 3,
    title: 'Open issue: the work screens',
    actor: 'system',
    body: ['## Second version', '', ...sameLines, 'The last line, changed.'].join('\n'),
  }),
];

/** Open issues of both kinds: top-level, and a child (shown with its parent). */
export const OPEN_ISSUES: Issue[] = [issue({ id: 17, title: 'Open issue: top-level' }), children[0]];
