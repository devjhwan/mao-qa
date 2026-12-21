/** /work: the summary tiles, Active jobs, Release PRs and Open issues. */

import { boardRoutes, failing } from './fixtures/api';
import { issueOf, jobOf } from './fixtures/build';
import { ACTIVE, JOBS, manyIssues, manyJobs, noSpacesIssue, noSpacesJob, OPEN_ISSUES, PROJECTS } from './fixtures/states';
import { COULD_NOT_REFRESH, expectScreen, test } from './fixtures/screen';

const ALL = Object.values(JOBS).map(({ job }) => jobOf(job));

test('every active job state, a release and open issues', async ({ page, work, isMobile }) => {
  work.answer(boardRoutes(ALL, OPEN_ISSUES, PROJECTS));
  await expectScreen(page, '/work', [
    // Phone cards (job 79) show the pipeline with step names instead of a row's step text.
    ...ACTIVE.flatMap((state) => (isMobile ? [JOBS[state].job.title] : [JOBS[state].job.title, JOBS[state].step])),
    JOBS.needsPerson.job.detail,
    'Release PR #31',
    JOBS.staged.job.title,
    OPEN_ISSUES[0].title,
    'Parent #12',
  ]);
});

test('empty lists', async ({ page, work }) => {
  work.answer(boardRoutes([], [], PROJECTS));
  await expectScreen(page, '/work', ['No active jobs', 'Nothing to release', 'No open issues']);
});

test('lists longer than a card shows', async ({ page, work }) => {
  work.answer(boardRoutes(manyJobs(15), manyIssues(15), PROJECTS));
  await expectScreen(page, '/work', ['Running job 200', 'Open issue 300', 'Show more']);
});

test('titles without spaces', async ({ page, work }) => {
  work.answer(boardRoutes([jobOf(noSpacesJob)], [issueOf(noSpacesIssue)], PROJECTS));
  await expectScreen(page, '/work', [noSpacesJob.title, noSpacesIssue.title]);
});

test('MAO unavailable (502)', async ({ page, work }) => {
  work.answer(failing(boardRoutes([], [], PROJECTS), 502));
  await expectScreen(page, '/work', [COULD_NOT_REFRESH]);
});
