/** /work/issues, /work/issues/{id} and /work/issues/{id}/revisions/{rev}. */

import { failing, issueListRoutes, issueRoutes, revisionRoutes } from './fixtures/api';
import { issueOf } from './fixtures/build';
import {
  children,
  closedIssue,
  JOBS,
  manyIssues,
  noSpacesIssue,
  OPEN_ISSUES,
  parentIssue,
  parentJobs,
  PROJECTS,
  REVISIONS,
} from './fixtures/states';
import { COULD_NOT_REFRESH, expectScreen, test } from './fixtures/screen';

test.describe('/work/issues', () => {
  test('open issues, top-level and child', async ({ page, work }) => {
    work.answer(issueListRoutes(OPEN_ISSUES, PROJECTS));
    await expectScreen(page, '/work/issues', [OPEN_ISSUES[0].title, OPEN_ISSUES[1].title, 'Parent #12', 'Open', '1 / 1']);
  });

  test('a title without spaces', async ({ page, work }) => {
    work.answer(issueListRoutes([issueOf(noSpacesIssue)], PROJECTS));
    await expectScreen(page, '/work/issues', [noSpacesIssue.title]);
  });

  test('more than one page', async ({ page, work }) => {
    work.answer(issueListRoutes(manyIssues(25), PROJECTS));
    await expectScreen(page, '/work/issues', ['Open issue 300', '1 / 2']);
  });

  test('no issues', async ({ page, work }) => {
    work.answer(issueListRoutes([], PROJECTS));
    await expectScreen(page, '/work/issues', ['No issues']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(issueListRoutes([], PROJECTS), 502));
    await expectScreen(page, '/work/issues', [COULD_NOT_REFRESH]);
  });
});

test.describe('/work/issues/{id}', () => {
  test('open issue with child issues, linked jobs, a long body and Activity', async ({ page, work }) => {
    work.answer(issueRoutes(12, parentIssue, { children, jobs: parentJobs, projects: PROJECTS, revisions: REVISIONS }));
    await expectScreen(page, '/work/issues/12', [
      parentIssue.title,
      'Open',
      children[0].title,
      children[1].title,
      JOBS.running.job.title,
      JOBS.needsPerson.job.title,
      '1 released · 1 staged · 1 in progress · 0 queued · 1 blocked',
      'Background',
      'Show more',
      'system',
      '버전 2',
      '버전 3',
      'Show all',
    ]);
  });

  test('closed issue without jobs or child issues', async ({ page, work }) => {
    work.answer(issueRoutes(15, closedIssue, { projects: PROJECTS }));
    await expectScreen(page, '/work/issues/15', [closedIssue.title, 'Closed (done)', 'No linked jobs', 'No child issues']);
  });

  test('a title without spaces', async ({ page, work }) => {
    work.answer(issueRoutes(16, noSpacesIssue, { projects: PROJECTS }));
    await expectScreen(page, '/work/issues/16', [noSpacesIssue.title, 'issue #12']);
  });

  test('unknown issue (404)', async ({ page, work }) => {
    work.answer(issueRoutes(999, null, { projects: PROJECTS }));
    await expectScreen(page, '/work/issues/999', ['issue #999 not found']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(issueRoutes(15, closedIssue, { projects: PROJECTS }), 502));
    await expectScreen(page, '/work/issues/15', [COULD_NOT_REFRESH]);
  });
});

test.describe('/work/issues/{id}/revisions/{rev}', () => {
  test('first revision', async ({ page, work }) => {
    work.answer(revisionRoutes(12, REVISIONS, 1));
    await expectScreen(page, '/work/issues/12/revisions/1', ['버전 1 / 3', REVISIONS[0].title, 'First version']);
  });

  test('a later revision with its changes', async ({ page, work }) => {
    work.answer(revisionRoutes(12, REVISIONS, 2));
    await expectScreen(page, '/work/issues/12/revisions/2', ['버전 2 / 3', '변경 사항', '버전 1와 비교', 'Second version']);
  });

  test('unchanged lines folded', async ({ page, work }) => {
    work.answer(revisionRoutes(12, REVISIONS, 3));
    await expectScreen(page, '/work/issues/12/revisions/3', ['버전 3 / 3', '추가 1줄 · 삭제 1줄', /변경 없는 \d+줄 펼치기/, 'system']);
  });

  test('unknown revision', async ({ page, work }) => {
    work.answer(revisionRoutes(12, REVISIONS, 99));
    await expectScreen(page, '/work/issues/12/revisions/99', ['issue #12 revision 99 not found']);
  });

  test('MAO unavailable (502)', async ({ page, work }) => {
    work.answer(failing(revisionRoutes(12, REVISIONS, 2), 502));
    await expectScreen(page, '/work/issues/12/revisions/2', [COULD_NOT_REFRESH]);
  });
});
