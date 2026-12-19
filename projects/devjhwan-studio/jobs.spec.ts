/** /work/jobs and /work/jobs/{id}. */

import { failing, jobListRoutes, jobRoutes } from './fixtures/api';
import { jobOf } from './fixtures/build';
import { ALL_JOBS, busyJob, JOBS, manyJobs, noSpacesJob, PROJECTS, type JobState } from './fixtures/states';
import { COULD_NOT_REFRESH, expectScreen, test } from './fixtures/screen';

test.describe('/work/jobs', () => {
  test('a job in every state', async ({ page, work }) => {
    work.answer(jobListRoutes(ALL_JOBS, PROJECTS));
    await expectScreen(page, '/work/jobs', [
      ...Object.values(JOBS).flatMap(({ job, label }) => [job.title, label]),
      '1 / 1',
    ]);
  });

  test('more than one page', async ({ page, work }) => {
    work.answer(jobListRoutes(manyJobs(45), PROJECTS));
    await expectScreen(page, '/work/jobs', ['Running job 200', 'Running job 219', '1 / 3']);
  });

  test('no jobs', async ({ page, work }) => {
    work.answer(jobListRoutes([], PROJECTS));
    await expectScreen(page, '/work/jobs', ['No jobs']);
  });

  test('a title without spaces', async ({ page, work }) => {
    work.answer(jobListRoutes([jobOf(noSpacesJob)], PROJECTS));
    await expectScreen(page, '/work/jobs', [noSpacesJob.title]);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(jobListRoutes([], PROJECTS), 502));
    await expectScreen(page, '/work/jobs', [COULD_NOT_REFRESH]);
  });
});

test.describe('/work/jobs/{id}', () => {
  for (const [state, { job, label }] of Object.entries(JOBS) as [JobState, (typeof JOBS)[JobState]][]) {
    test(`${state} job`, async ({ page, work }) => {
      work.answer(jobRoutes(job.id, job, PROJECTS));
      await expectScreen(page, `/work/jobs/${job.id}`, [job.title, label, ...(job.detail ? [job.detail] : []), 'Activity']);
    });
  }

  test('a title without spaces and a long request', async ({ page, work }) => {
    work.answer(jobRoutes(noSpacesJob.id, noSpacesJob, PROJECTS));
    await expectScreen(page, `/work/jobs/${noSpacesJob.id}`, [noSpacesJob.title, 'Request']);
  });

  test('more events than Activity shows', async ({ page, work }) => {
    work.answer(jobRoutes(busyJob.id, busyJob, PROJECTS));
    await expectScreen(page, `/work/jobs/${busyJob.id}`, [busyJob.title, 'ci_waiting', 'Show all']);
  });

  test('unknown job (404)', async ({ page, work }) => {
    work.answer(jobRoutes(999, null, PROJECTS));
    await expectScreen(page, '/work/jobs/999', ['job #999 not found']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(jobRoutes(JOBS.running.job.id, JOBS.running.job, PROJECTS), 502));
    await expectScreen(page, `/work/jobs/${JOBS.running.job.id}`, [COULD_NOT_REFRESH]);
  });
});
