/**
 * Active jobs on /work and a project page (jobs 78 and 79): the order of the jobs on both sizes, a phone card's
 * layout and pipeline, and where the phone scroller stays when the list refreshes.
 */

import type { Locator, Page } from '@playwright/test';
import { boardRoutes, jobRoutes, projectRoutes } from './fixtures/api';
import { at, job, jobDetail } from './fixtures/build';
import { expect, test } from './fixtures/screen';
import { LAB, manyIssues, PROJECTS, STUDIO, STUDIO_STATS } from './fixtures/states';
import type { Job } from './fixtures/types';

/**
 * Active jobs in an order no rule gives by itself: ids not in updated order, queued jobs ready and waiting mixed.
 * Expected: Blocked by id, In progress by id, queued jobs whose depends are all staged or released (or none) by
 * id, then queued jobs still waiting by id.
 */
const MIXED: Job[] = [
  job({ id: 30, state: 'failed', stage: 'ci', detail: 'not ready in time: test: failure', updated_at: at(50) }),
  job({ id: 25, state: 'checking', stage: 'ci', detail: 'needs a person to merge: changes .github/workflows/deploy.yml', updated_at: at(1) }),
  job({ id: 40, state: 'running', updated_at: at(90) }),
  job({ id: 22, state: 'running', updated_at: at(2) }),
  job({ id: 50, state: 'queued', depends: [60], updated_at: at(3) }), // waits for a queued job
  job({ id: 51, state: 'queued', depends: [], updated_at: at(80) }),
  job({ id: 52, state: 'queued', depends: [70], updated_at: at(4) }), // its dependency is staged
  job({ id: 53, state: 'queued', depends: [999], updated_at: at(5) }), // its dependency is not in the data
  job({ id: 45, state: 'queued', updated_at: at(70) }), // no depends field at all
  job({ id: 60, state: 'queued', depends: [], updated_at: at(6) }),
  job({ id: 70, state: 'staged', stage: 'release', release_pr: 31, updated_at: at(7) }),
];
const MIXED_ORDER = [25, 30, 22, 40, 45, 51, 52, 60, 50, 53];

/** A small list for the scroll tests: four running jobs, ids 11 to 14. */
const running = (...ids: number[]) => ids.map((id) => job({ id, state: 'running', title: `Running job ${id}` }));

const activeSection = (page: Page) =>
  page.locator('section', { has: page.getByRole('heading', { name: 'Active jobs', exact: true }) });

/** The job ids of the Active jobs rows or cards, in the order shown. */
async function shownIds(page: Page): Promise<number[]> {
  const texts = await activeSection(page).locator('ul.work-list > li').allTextContents();
  return texts.map((text) => Number(/job #(\d+)/.exec(text)?.[1]));
}

/** Refreshes /work now, as the site does when the tab becomes visible again. */
async function refresh(page: Page) {
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
}

/** The job of the phone card whose left edge is nearest the scroller's left edge, and the scroller's scrollLeft. */
async function inView(scroller: Locator): Promise<{ id: number; left: number }> {
  return scroller.evaluate((list) => {
    const start = list.getBoundingClientRect().left;
    let best = { id: -1, distance: Infinity };
    for (const card of Array.from(list.children)) {
      const distance = Math.abs(card.getBoundingClientRect().left - start);
      if (distance < best.distance) best = { id: Number(/job #(\d+)/.exec(card.textContent ?? '')?.[1]), distance };
    }
    return { id: best.id, left: list.scrollLeft };
  });
}

/** Waits until the scroller has stopped moving (smooth scrolls and snapping end). */
async function settled(scroller: Locator) {
  let last = -1;
  await expect
    .poll(async () => {
      const now = await scroller.evaluate((list) => list.scrollLeft);
      const still = now === last;
      last = now;
      return still;
    }, { intervals: [150] })
    .toBe(true);
}

test.describe('order', () => {
  test('Overview: Blocked and In progress by id, then ready queued jobs, then those waiting for a dependency', async ({ page, work }) => {
    work.answer(boardRoutes(MIXED, [], PROJECTS));
    await page.goto('/work');
    await expect(activeSection(page).getByText('job #53').first()).toBeAttached();
    expect(await shownIds(page)).toEqual(MIXED_ORDER);
  });

  test('project page: the same order', async ({ page, work }) => {
    work.answer(projectRoutes(STUDIO.id, PROJECTS, MIXED, [], STUDIO_STATS));
    await page.goto(`/work/projects/${STUDIO.id}`);
    await expect(activeSection(page).getByText('job #53').first()).toBeAttached();
    expect(await shownIds(page)).toEqual(MIXED_ORDER);
  });

  test('project page: a dependency released in the project is met, one it does not load is not', async ({ page, work }) => {
    // The project page also loads the project's latest released jobs, so job 60 counts as met there; job 72 is
    // staged on another project, which a project page never loads.
    const jobs: Job[] = [
      job({ id: 70, state: 'queued', depends: [72] }),
      job({ id: 71, state: 'queued', depends: [60] }),
      job({ id: 60, state: 'released', stage: 'done', release_pr: 30 }),
      job({ id: 65, state: 'running' }),
    ];
    work.answer(projectRoutes(STUDIO.id, PROJECTS, jobs, [], STUDIO_STATS));
    await page.goto(`/work/projects/${STUDIO.id}`);
    await expect(activeSection(page).getByText('job #70').first()).toBeAttached();
    expect(await shownIds(page)).toEqual([65, 71, 70]);
  });

  test('a refresh with newer updated times does not reorder the jobs', async ({ page, work }) => {
    work.answer(boardRoutes(MIXED, [], PROJECTS));
    await page.goto('/work');
    await expect(activeSection(page).getByText('job #53').first()).toBeAttached();
    // Every job is updated again, oldest id last: newest-updated-first would turn the order around.
    const touched = MIXED.map((item) => ({ ...item, updated_at: at(-item.id) }));
    work.answer(boardRoutes(touched, [], PROJECTS));
    await refresh(page);
    await expect.poll(() => shownIds(page)).toEqual(MIXED_ORDER);
    // A queued job whose dependency became staged moves up among the ready ones.
    work.answer(boardRoutes(touched.map((item) => (item.id === 60 ? { ...item, state: 'staged' as const } : item)), [], PROJECTS));
    await refresh(page);
    await expect.poll(() => shownIds(page)).toEqual([25, 30, 22, 40, 45, 50, 51, 52, 53]);
  });
});

test.describe('phone card', () => {
  test.skip(({ isMobile }) => !isMobile, 'phone cards only');

  test('label and time, title, meta, message, then the pipeline at the bottom', async ({ page, work }) => {
    const blocked = job({ id: 30, state: 'failed', stage: 'ci', detail: 'not ready in time: test: failure\nmore', issue_id: 7, title: 'Blocked card' });
    const merging = job({ id: 31, state: 'checking', stage: 'merge', detail: 'GitHub refused the merge (409)', title: 'Merging card' });
    const queued = job({ id: 32, state: 'queued', project_id: LAB.id, title: 'Queued card' });
    work.answer(boardRoutes([blocked, merging, queued], [], PROJECTS));
    await page.goto('/work');
    const cards = activeSection(page).locator('ul.work-swipe > li');
    await expect(cards).toHaveCount(3);

    const layout = (card: Locator) =>
      card.evaluate((li) => {
        const box = (el: Element | null) => (el ? el.getBoundingClientRect() : null);
        const style = (el: Element | null) => (el ? getComputedStyle(el) : null);
        const kids = Array.from(li.children);
        const top = kids[0];
        const pipeline = li.querySelector('.work-pipeline');
        const pill = li.querySelector('.work-pill');
        const time = li.querySelector('time');
        const title = kids[1];
        const meta = kids[2];
        const message = kids.length === 5 ? kids[3] : null;
        const steps = Array.from(pipeline?.querySelectorAll('.work-step') ?? []);
        const root = getComputedStyle(document.documentElement);
        const probe = (variable: string) => {
          const span = document.createElement('span');
          span.style.color = `var(${variable})`;
          document.body.append(span);
          const value = getComputedStyle(span).color;
          span.remove();
          return value;
        };
        return {
          count: kids.length,
          pipelineLast: kids[kids.length - 1] === pipeline,
          pillInTop: top.contains(pill),
          timeInTop: top.contains(time),
          pillLeftOfTime: box(pill)!.right <= box(time)!.left,
          sameRow: Math.abs(box(pill)!.top + box(pill)!.height / 2 - (box(time)!.top + box(time)!.height / 2)) < 4,
          titleText: title.textContent,
          titleSize: style(title)!.fontSize,
          titleWeight: style(title)!.fontWeight,
          titleWrap: style(title)!.overflowWrap,
          titleBelowTop: box(title)!.top >= box(top)!.bottom,
          metaText: meta.textContent,
          metaSize: style(meta)!.fontSize,
          metaMuted: style(meta)!.color === probe('--color-muted'),
          metaBelowTitle: box(meta)!.top >= box(title)!.bottom,
          messageText: message?.textContent ?? null,
          messageSize: message ? style(message)!.fontSize : null,
          messageColor: message ? style(message)!.color : null,
          warning: probe('--color-warning'),
          muted: probe('--color-muted'),
          pipelineBorder: style(pipeline)!.borderTopStyle,
          pipelineAtBottom: box(li)!.bottom - box(pipeline)!.bottom,
          paddingBottom: parseFloat(style(li)!.paddingBottom) + parseFloat(style(li)!.borderBottomWidth),
          pipelineDisplay: style(pipeline)!.display,
          stepNames: steps.map((step) => (step.textContent ?? '').replace(/\u00ad/g, '')),
          stepWidths: steps.map((step) => Math.round(box(step)!.width)),
          dots: steps.map((step) => {
            const dot = box(step.querySelector('.work-dot'))!;
            return [Math.round(dot.width), Math.round(dot.height)];
          }),
          nameSize: steps.length ? style(steps[0])!.fontSize : null,
          nameUnderDot: steps.every((step) => {
            const dot = box(step.querySelector('.work-dot'))!;
            const range = document.createRange();
            const text = Array.from(step.childNodes).find((node) => node.nodeType === Node.TEXT_NODE);
            if (!text) return false;
            range.selectNodeContents(text);
            return range.getBoundingClientRect().top >= dot.bottom - 1;
          }),
          marks: steps.map((step) => step.className.replace('work-step ', '')),
        };
      });

    const first = await layout(cards.nth(0));
    expect(first).toMatchObject({
      count: 5,
      pipelineLast: true,
      pillInTop: true,
      timeInTop: true,
      pillLeftOfTime: true,
      sameRow: true,
      titleSize: '17px',
      titleWeight: '600',
      titleBelowTop: true,
      metaText: 'job #30 · devjhwan-studio · issue #7',
      metaSize: '13px',
      metaMuted: true,
      metaBelowTitle: true,
      messageText: 'not ready in time: test: failure',
      messageSize: '14px',
      pipelineBorder: 'solid',
      pipelineDisplay: 'grid',
      stepNames: ['Implement', 'CI', 'QA', 'Staged', 'Released'],
      dots: Array(5).fill([22, 22]),
      nameSize: '12px',
      nameUnderDot: true,
      marks: ['work-step--done', 'work-step--failed', 'work-step--not-started', 'work-step--not-started', 'work-step--not-started'],
    });
    expect(first.titleText).toContain('Blocked card');
    expect(first.messageColor).toBe(first.warning);
    expect(Math.abs(first.pipelineAtBottom - first.paddingBottom)).toBeLessThanOrEqual(1);
    expect(Math.max(...first.stepWidths) - Math.min(...first.stepWidths)).toBeLessThanOrEqual(1);

    const second = await layout(cards.nth(1));
    expect(second).toMatchObject({ count: 5, messageText: 'GitHub refused the merge (409)', messageSize: '14px' });
    expect(second.messageColor).toBe(second.muted);

    // No message, and a project without QA: four columns. The shorter card's pipeline still sits at its bottom.
    const third = await layout(cards.nth(2));
    expect(third).toMatchObject({ count: 4, pipelineLast: true, metaText: 'job #32 · mao-lab', stepNames: ['Implement', 'CI', 'Staged', 'Released'] });
    expect(Math.abs(third.pipelineAtBottom - third.paddingBottom)).toBeLessThanOrEqual(1);
    expect(Math.max(...third.stepWidths) - Math.min(...third.stepWidths)).toBeLessThanOrEqual(1);

    // Cards share one height; the page never scrolls sideways.
    const heights = await cards.evaluateAll((items) => items.map((item) => Math.round(item.getBoundingClientRect().height)));
    expect(new Set(heights).size).toBe(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });

  test('clicking a card still opens the job panel', async ({ page, work }) => {
    work.answer({ ...boardRoutes(running(11, 12), [], PROJECTS), ...jobRoutes(11, jobDetail({ id: 11, state: 'running', title: 'Running job 11' }), PROJECTS) });
    await page.goto('/work');
    await activeSection(page).locator('ul.work-swipe > li').first().getByRole('link').click();
    await expect(page.getByRole('dialog')).toBeVisible();
  });
});

test.describe('desktop row', () => {
  test.skip(({ isMobile }) => isMobile, 'desktop rows only');

  test('keeps the title with its label, the meta line and the one-line pipeline with its step text', async ({ page, work }) => {
    work.answer(boardRoutes([job({ id: 30, state: 'failed', stage: 'ci', detail: 'not ready in time: test: failure' })], [], PROJECTS));
    await page.goto('/work');
    const row = activeSection(page).locator('ul.work-list > li');
    await expect(row).toHaveCount(1);
    expect(await row.evaluate((li) => Array.from(li.children).map((child) => child.className))).toEqual([
      'work-row-head',
      'work-row-meta',
      'work-meta',
      'work-row-pipeline',
    ]);
    await expect(row.locator('.work-row-head .work-pill')).toHaveText('Blocked');
    await expect(row.locator('.work-step-status')).toHaveText('CI failed');
    await expect(row.locator('.work-pipeline')).toHaveClass('work-pipeline');
    await expect(row.locator('.work-pipeline')).toHaveText('');
    await expect(activeSection(page).locator('.work-swipe')).toHaveCount(0);
  });
});

test.describe('phone scroller on refresh', () => {
  test.skip(({ isMobile }) => !isMobile, 'the scroller is phone only');

  test('without the reader scrolling it stays at the first card when the list changes', async ({ page, work }) => {
    work.answer(boardRoutes(running(11, 12, 13, 14), [], PROJECTS));
    await page.goto('/work');
    const scroller = activeSection(page).locator('ul.work-swipe');
    await expect(scroller.locator('> li')).toHaveCount(4);

    // A Blocked job arrives in front: the card that was first moves to second place.
    work.answer(boardRoutes([job({ id: 15, state: 'failed', detail: 'stopped' }), ...running(11, 12, 13, 14)], [], PROJECTS));
    await refresh(page);
    await expect(scroller.locator('> li')).toHaveCount(5);
    await page.waitForTimeout(500);
    expect(await inView(scroller)).toEqual({ id: 15, left: 0 });

    // The first job leaves.
    work.answer(boardRoutes(running(11, 12, 13, 14), [], PROJECTS));
    await refresh(page);
    await expect(scroller.locator('> li')).toHaveCount(4);
    await page.waitForTimeout(500);
    expect(await inView(scroller)).toEqual({ id: 11, left: 0 });
  });

  /** Taps and vertical page swipes touch the scroller without scrolling it, so the first card stays in view. */
  for (const how of ['tap on a card that opens its panel', 'vertical page swipe over the cards'] as const) {
    test(`a ${how} is not scrolling the scroller: the first card stays in view after a refresh`, async ({ page, work }) => {
      const board = boardRoutes(running(11, 12, 13, 14), manyIssues(15), PROJECTS);
      work.answer({ ...board, ...jobRoutes(11, jobDetail({ id: 11, state: 'running', title: 'Running job 11' }), PROJECTS) });
      await page.goto('/work');
      const scroller = activeSection(page).locator('ul.work-swipe');
      await expect(scroller.locator('> li')).toHaveCount(4);
      await scroller.scrollIntoViewIfNeeded();

      if (how === 'tap on a card that opens its panel') {
        await scroller.locator('> li').first().getByRole('link').tap();
        await expect(page.getByRole('dialog')).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(page.getByRole('dialog')).toBeHidden();
      } else {
        const box = (await scroller.boundingBox())!;
        const client = await page.context().newCDPSession(page);
        const x = Math.round(box.x + box.width / 2);
        let y = Math.round(box.y + box.height * 0.8);
        const pageTop = await page.evaluate(() => window.scrollY);
        await client.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
        for (let i = 0; i < 8; i++) {
          y -= 20;
          await client.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
          await page.waitForTimeout(30);
        }
        await client.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
        await expect.poll(() => page.evaluate(() => window.scrollY), 'the page scrolled down').toBeGreaterThan(pageTop);
      }
      await settled(scroller);
      expect(await inView(scroller), 'the scroller did not move').toEqual({ id: 11, left: 0 });

      // A Blocked job arrives in front of job 11.
      work.answer(boardRoutes([job({ id: 15, state: 'failed', detail: 'stopped' }), ...running(11, 12, 13, 14)], manyIssues(15), PROJECTS));
      await refresh(page);
      await expect(scroller.locator('> li')).toHaveCount(5);
      await settled(scroller);
      expect(await inView(scroller), 'still at the first card').toEqual({ id: 15, left: 0 });
    });
  }

  for (const how of ['Next button', 'arrow key', 'touch swipe'] as const) {
    test(`after the reader scrolls (${how}) the same job stays in view, without animation`, async ({ page, work }) => {
      work.answer(boardRoutes(running(11, 12, 13, 14), [], PROJECTS));
      await page.goto('/work');
      const section = activeSection(page);
      const scroller = section.locator('ul.work-swipe');
      await expect(scroller.locator('> li')).toHaveCount(4);

      if (how === 'Next button') {
        await section.getByRole('button', { name: 'Next jobs' }).click();
      } else if (how === 'arrow key') {
        await scroller.focus();
        await page.keyboard.press('ArrowRight');
      } else {
        // A short finger swipe to the left on the cards.
        await scroller.scrollIntoViewIfNeeded();
        const box = (await scroller.boundingBox())!;
        const client = await page.context().newCDPSession(page);
        const y = Math.round(box.y + box.height / 2);
        let x = Math.round(box.x + box.width * 0.8);
        await client.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
        for (let i = 0; i < 8; i++) {
          x -= 20;
          await client.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
          await page.waitForTimeout(30);
        }
        await client.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      }
      await settled(scroller);
      const before = (await inView(scroller)).id;
      if (how === 'touch swipe') expect(before, 'the swipe moved off the first card').not.toBe(11);
      else expect(before).toBe(12);

      // Record every scroll position from now on.
      await scroller.evaluate((list) => {
        (window as unknown as { seen: number[] }).seen = [];
        list.addEventListener('scroll', () => (window as unknown as { seen: number[] }).seen.push(list.scrollLeft));
      });

      // Two jobs arrive in front of every card.
      const grown = [9, 11, 12, 13, 14];
      work.answer(boardRoutes([job({ id: 15, state: 'failed', detail: 'stopped' }), ...running(...grown)], [], PROJECTS));
      await refresh(page);
      await expect(scroller.locator('> li')).toHaveCount(6);
      await settled(scroller);
      const kept = await inView(scroller);
      expect(kept.id).toBe(before);
      const seen = await page.evaluate(() => (window as unknown as { seen: number[] }).seen);
      expect(seen.filter((left) => Math.abs(left - kept.left) > 1), 'positions passed through on the way').toEqual([]);

      // That job leaves: the scroller stays at the same place, now the next job's card.
      const order = [15, ...grown];
      const place = order.indexOf(before);
      const left = order.filter((id) => id !== before);
      work.answer(boardRoutes([job({ id: 15, state: 'failed', detail: 'stopped' }), ...running(...grown.filter((id) => id !== before))], [], PROJECTS));
      await refresh(page);
      await expect(scroller.locator('> li')).toHaveCount(5);
      await settled(scroller);
      expect((await inView(scroller)).id).toBe(left[Math.min(place, left.length - 1)]);
    });
  }
});
