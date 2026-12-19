/** /work/projects and /work/projects/{id}. */

import { boardRoutes, failing, projectRoutes } from './fixtures/api';
import { ALL_JOBS, JOBS, LAB, manyJobs, OPEN_ISSUES, PROJECTS, STUDIO } from './fixtures/states';
import { COULD_NOT_REFRESH, expectScreen, test } from './fixtures/screen';

test.describe('/work/projects', () => {
  test('projects with counts and one all clear', async ({ page, work }) => {
    work.answer(boardRoutes(ALL_JOBS, OPEN_ISSUES, PROJECTS));
    await expectScreen(page, '/work/projects', [STUDIO.name, STUDIO.description, '1 staged', '2 blocked', LAB.name, 'All clear']);
  });

  test('no projects', async ({ page, work }) => {
    work.answer(boardRoutes([], [], []));
    await expectScreen(page, '/work/projects', ['No projects']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(boardRoutes([], [], PROJECTS), 502));
    await expectScreen(page, '/work/projects', [COULD_NOT_REFRESH]);
  });
});

test.describe('/work/projects/{id}', () => {
  const path = `/work/projects/${STUDIO.id}`;

  test('a release, active jobs, open issues and finished jobs', async ({ page, work }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, ALL_JOBS, OPEN_ISSUES));
    await expectScreen(page, path, [
      STUDIO.repo,
      'Release PR #31',
      JOBS.staged.job.title,
      JOBS.needsPerson.job.title,
      JOBS.queued.job.title,
      OPEN_ISSUES[0].title,
      JOBS.released.job.title,
      JOBS.cancelled.job.title,
    ]);
  });

  test('nothing in any section', async ({ page, work }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, [], []));
    await expectScreen(page, path, ['Nothing to release', 'No active jobs', 'No open issues', 'No finished jobs']);
  });

  test('more active jobs than a card shows', async ({ page, work }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, manyJobs(15), []));
    await expectScreen(page, path, ['Running job 200', 'Show more']);
  });

  test('unknown project', async ({ page, work }) => {
    work.answer(projectRoutes('nope', PROJECTS, [], []));
    await expectScreen(page, '/work/projects/nope', ['project nope not found']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(projectRoutes(STUDIO.id, PROJECTS, [], []), 502));
    await expectScreen(page, path, [COULD_NOT_REFRESH]);
  });
});
