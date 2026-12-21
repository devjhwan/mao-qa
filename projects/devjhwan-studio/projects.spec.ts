/** /work/projects and /work/projects/{id}. */

import { boardRoutes, failing, projectRoutes } from './fixtures/api';
import { weeklyStats } from './fixtures/build';
import { ALL_JOBS, JOBS, LAB, manyJobs, OPEN_ISSUES, PROJECTS, STUDIO, STUDIO_STATS } from './fixtures/states';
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
    work.answer(projectRoutes(STUDIO.id, PROJECTS, ALL_JOBS, OPEN_ISSUES, STUDIO_STATS));
    await expectScreen(page, path, [
      STUDIO.repo,
      'Release PR #31',
      JOBS.staged.job.title,
      JOBS.needsPerson.job.title,
      JOBS.queued.job.title,
      OPEN_ISSUES[0].title,
      JOBS.released.job.title,
      JOBS.cancelled.job.title,
      'Last 12 weeks',
    ]);
  });

  test('nothing in any section', async ({ page, work }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, [], [], weeklyStats(STUDIO.id, Array(12).fill(0))));
    await expectScreen(page, path, ['Nothing to release', 'No active jobs', 'No open issues', 'No finished jobs']);
  });

  test('more active jobs than a card shows', async ({ page, work, isMobile }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, manyJobs(15), [], STUDIO_STATS));
    // On phones Active jobs are swipe cards without the card fold (job 78), so there is no Show more.
    await expectScreen(page, path, isMobile ? ['Running job 200', 'Running job 214'] : ['Running job 200', 'Show more']);
  });

  test('stats unavailable (502)', async ({ page, work }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, ALL_JOBS, OPEN_ISSUES, null));
    await expectScreen(page, path, [JOBS.staged.job.title, "Couldn't load the stats"]);
  });

  test('unknown project', async ({ page, work }) => {
    work.answer(projectRoutes('nope', PROJECTS, [], [], null));
    await expectScreen(page, '/work/projects/nope', ['project nope not found']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(projectRoutes(STUDIO.id, PROJECTS, [], [], null), 502));
    await expectScreen(page, path, [COULD_NOT_REFRESH]);
  });
});
