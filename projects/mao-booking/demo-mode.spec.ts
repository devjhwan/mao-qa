/**
 * Demo mode (BOOKING_DEMO=1): reset, daily reset, caps, the 40-character limit and the demo data, over HTTP.
 *
 * The main instance runs without demo mode; `demo` and `anonymous` talk to the instance in demo mode
 * (project.toml [instances.demo]).
 */
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { expect, test, type APIRequestContext, type APIResponse } from '@playwright/test';
import { apiOnly, book, client, json, MAIN_INSTANCE, setNow } from './api';

apiOnly();

const DEMO_RESOURCES = { 'room-a': 'Room A', 'room-b': 'Room B', 'focus-booth': 'Focus Booth', 'board-room': 'Board Room' };
const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri'];
/** Demo mode checks every 30 seconds whether the daily reset time (04:00 America/Chicago) has come. */
const DAILY_CHECK_MS = 30_000;
/**
 * The demo instance's test clock is first moved to this reset time, so the daily reset runs once and the next one is
 * due a day later. Tests use earlier dates, so the daily reset never runs in the middle of them.
 */
const PARKED_RESET = '2099-01-01T04:00';
const TOO_LONG = 'input strings must be at most 40 characters';

type Params = Record<string, string | number>;

async function get(api: APIRequestContext, path: string, params: Params = {}): Promise<any> {
  return json(await api.get(path, { params }), 200);
}

async function contents(api: APIRequestContext, path: string, params: Params = {}): Promise<any[]> {
  return (await get(api, path, params)).contents;
}

function withoutId({ id, ...rest }: any): object {
  return rest;
}

/** Everything a visitor or the admin can see, without generated ids. */
async function state(api: APIRequestContext): Promise<any> {
  const resources = await contents(api, '/resources', { size: 100 });
  const closures: Record<string, object[]> = {};
  for (const { id } of resources) closures[id] = (await get(api, `/resources/${id}/closures`)).map(withoutId);
  return {
    settings: await get(api, '/settings'),
    resources,
    holidays: await contents(api, '/holidays', { size: 100 }),
    closures,
    bookings: (await contents(api, '/bookings', { size: 100 })).map(withoutId),
  };
}

/** The dates that have bookings, in order. */
async function bookedDays(api: APIRequestContext): Promise<string[]> {
  return [...new Set((await contents(api, '/bookings')).map(b => b.start.slice(0, 10)))].sort();
}

/** Adds the resources `${prefix}-0` to `${prefix}-${count - 1}` at the same time; the statuses, sorted. */
async function addResources(api: APIRequestContext, prefix: string, count: number): Promise<number[]> {
  const replies = await Promise.all(Array.from({ length: count }, (_, i) =>
    api.post('/resources', { data: { id: `${prefix}-${i}`, name: prefix[0] } })));
  return replies.map(r => r.status()).sort();
}

/** Waits until the demo data has been written at `at` (its log entries carry that time). */
async function expectDailyReset(api: APIRequestContext, at: string): Promise<void> {
  await expect.poll(async () => {
    const logs = await contents(api, '/logs', { type: 'resource.added' });
    return logs.length > 0 && logs.every(entry => entry.at === `${at}:00`);
  }, { message: `the daily reset ran at ${at}`, timeout: DAILY_CHECK_MS + 10_000, intervals: [1000] }).toBe(true);
}

test('without demo mode, reset is 404 and no demo limits apply', { lock: MAIN_INSTANCE }, async () => {
  const main = await client();
  const visitor = await client(false);
  await json(await main.post('/test/reset'), 200);
  try {
    expect((await visitor.post('/demo/reset')).status()).toBe(404);
    expect((await main.post('/demo/reset')).status()).toBe(404);
    expect((await get(main, '/resources')).total_length).toBe(0);
    await json(await main.post('/resources', { data: { id: 'r'.repeat(41), name: 'n'.repeat(41) } }), 201);
    await get(main, '/resources', { ['x'.repeat(41)]: 'y'.repeat(41) });
    await json(await main.get('/me/bookings', { headers: { 'X-User-Id': 'u'.repeat(41) } }), 200);
    expect(await addResources(main, 'many', 51)).toEqual(Array(51).fill(201));
  } finally {
    await main.post('/test/reset');
    await main.dispose();
    await visitor.dispose();
  }
});

test.describe('in demo mode', () => {
  /** An admin client of the demo instance, and one without any headers. */
  let demo: APIRequestContext;
  let anonymous: APIRequestContext;

  test.beforeAll(async ({}, testInfo) => {
    if (testInfo.project.name === 'phone') return; // apiOnly skips every test
    demo = await client(true, 'QA_BASE_URL_DEMO');
    anonymous = await client(false, 'QA_BASE_URL_DEMO');
    // Once in a run: this hook runs again in a new worker after a failed test, but that reset time comes only once.
    // Playwright empties the output directory when a run starts.
    const parked = join(testInfo.project.outputDir, 'mao-booking-demo-parked');
    if (existsSync(parked)) return;
    testInfo.setTimeout(2 * DAILY_CHECK_MS);
    await setNow(demo, PARKED_RESET);
    await expectDailyReset(demo, PARKED_RESET);
    mkdirSync(testInfo.project.outputDir, { recursive: true });
    writeFileSync(parked, '');
  });

  test.afterAll(async () => {
    await demo?.dispose();
    await anonymous?.dispose();
  });

  // A Monday morning, and fresh demo data.
  test.beforeEach(async () => {
    await setNow(demo, '2026-12-07T09:00');
    await json(await demo.post('/demo/reset'), 200);
  });

  test.describe('the demo data', () => {
    test('initial data is relative to the reset day', async () => {
      const settings = await get(anonymous, '/settings');
      expect(settings.timezone).toBe('America/Chicago');
      for (const day of WEEKDAYS) expect(settings.weekly[day], day).toEqual([['08:00', '18:00']]);
      expect(settings.weekly.sat).toEqual([]);
      expect(settings.weekly.sun).toEqual([]);
      expect(settings.open_on_holidays).toBe(false);

      const resources = await contents(anonymous, '/resources');
      expect(Object.fromEntries(resources.map(r => [r.id, r.name]))).toEqual(DEMO_RESOURCES);
      const holidays = (await contents(anonymous, '/holidays', { size: 100 })).map(h => h.date);
      expect(holidays).toEqual(expect.arrayContaining(['2026-11-26', '2026-12-25', '2027-01-01', '2027-07-05']));

      for (const id of Object.keys(DEMO_RESOURCES)) {
        expect(await get(anonymous, `/resources/${id}/closures`), id).toHaveLength(id === 'board-room' ? 1 : 0);
      }

      // The clock is Monday 2026-12-07 09:00: the bookings are on the following open days.
      const bookings = await contents(demo, '/bookings');
      expect(new Set(bookings.map(b => b.user_id))).toEqual(new Set(['demo-carol']));
      for (const b of bookings) {
        expect(b.start > '2026-12-07T09:00' && b.start.slice(0, 10) <= '2026-12-14', b.start).toBe(true);
      }
      const taken = bookings[0];
      const time = taken.start.slice(11);
      const { free } = await get(anonymous, `/resources/${taken.resource_id}/availability`, { date: taken.start.slice(0, 10) });
      expect(free.filter(([start, end]: [string, string]) => start <= time && time < end)).toEqual([]);
      expect((await book(demo, taken.resource_id, taken.start, taken.end)).status()).toBe(409);
    });

    test('bookings follow the reset day across holidays', async () => {
      // Wednesday 2026-12-23: Thursday the 24th is open, Friday the 25th is Christmas, then the weekend.
      await setNow(demo, '2026-12-23T09:00');
      await json(await demo.post('/demo/reset'), 200);
      expect(await bookedDays(demo)).toEqual(['2026-12-24', '2026-12-28']);
    });

    // The Board Room override is there to show that a resource can differ from the shared settings. Reset in the week
    // of Christmas 2026 (a Friday), it must not fall on the holiday, when every room is closed anyway.
    test('the Board Room override differs from the shared settings in a holiday week', async () => {
      await setNow(demo, '2026-12-21T09:00');
      await json(await demo.post('/demo/reset'), 200);
      const closures = await get(anonymous, '/resources/board-room/closures');
      expect(closures).toHaveLength(1);
      const date = closures[0].start.slice(0, 10);
      const boardRoom = (await get(anonymous, '/resources/board-room/availability', { date })).free;
      const roomA = (await get(anonymous, '/resources/room-a/availability', { date })).free;
      expect(boardRoom, `the Board Room override on ${date} changes nothing: the facility is closed that day`).not.toEqual(roomA);
    });
  });

  test.describe('reset', () => {
    test('needs no token and restores everything', async () => {
      const initial = await state(demo);
      await demo.put('/settings', { data: { ...initial.settings, timezone: 'Asia/Tokyo' } });
      await demo.delete('/resources/room-b');
      await demo.patch('/resources/room-a', { data: { name: 'Renamed' } });
      await demo.post('/resources', { data: { id: 'extra', name: 'Extra' } });
      await demo.post('/holidays', { data: { date: '2026-12-08', name: 'Made up' } });
      await demo.delete('/holidays/2026-12-25');
      await demo.post('/resources/room-a/closures', { data: { start: '2026-12-09T08:00', end: '2026-12-09T18:00' } });
      await book(demo, 'focus-booth', '2026-12-10T08:00', '2026-12-10T09:00');
      expect(await state(demo)).not.toEqual(initial);

      expect(await json(await anonymous.post('/demo/reset'), 200)).toEqual({});
      expect(await state(demo)).toEqual(initial);
    });

    test('concurrent resets leave exactly the demo data', async () => {
      const initial = await state(demo);
      const replies = await Promise.all(Array.from({ length: 20 }, () => anonymous.post('/demo/reset')));
      expect(replies.map(r => r.status())).toEqual(Array(20).fill(200));
      expect(await state(demo)).toEqual(initial);
    });

    test('demo mode keeps admin endpoints behind the token', async () => {
      expect((await anonymous.post('/resources', { data: { id: 'x', name: 'x' } })).status()).toBe(401);
      expect((await anonymous.get('/bookings')).status()).toBe(401);
      expect((await anonymous.get('/logs')).status()).toBe(401);
      expect((await anonymous.put('/test/clock', { data: { now: '2026-12-07T09:00' } })).status()).toBe(401);
      expect((await anonymous.delete('/resources/room-a')).status()).toBe(401);
      expect((await anonymous.get('/demo/reset')).status()).toBe(405);
    });
  });

  test.describe('the 40-character limit', () => {
    const slot = { resource_id: 'room-a', start: '2026-12-08T15:00', end: '2026-12-08T16:00' };
    const cases: [string, () => Promise<APIResponse>][] = [
      ['a resource id', () => demo.post('/resources', { data: { id: 'x'.repeat(41), name: 'n' } })],
      ['a resource name', () => demo.post('/resources', { data: { id: 'x', name: 'n'.repeat(41) } })],
      ['an unknown key', () => demo.post('/resources', { data: { id: 'x', name: 'n', ['k'.repeat(41)]: 1 } })],
      ['a nested string', () => demo.post('/bookings', { data: { ...slot, note: ['n'.repeat(41)] } })],
      ['a new resource name', () => demo.patch('/resources/room-a', { data: { name: 'n'.repeat(41) } })],
      ['a holiday name', () => demo.post('/holidays', { data: { date: '2026-12-10', name: 'h'.repeat(41) } })],
      ['a query value', () => demo.get('/resources', { params: { page: '1'.repeat(41) } })],
      ['a query key', () => demo.get('/resources', { params: { ['k'.repeat(41)]: '1' } })],
      ['a user id', () => demo.post('/bookings', { headers: { 'X-User-Id': 'u'.repeat(41) }, data: slot })],
    ];
    for (const [input, send] of cases) {
      test(`${input} of 41 characters is 400 and changes nothing`, async () => {
        const before = await state(demo);
        expect(await json(await send(), 400)).toEqual({ detail: TOO_LONG });
        expect(await state(demo)).toEqual(before);
      });
    }

    test('40 characters are accepted', async () => {
      const [id, name, user] = ['r'.repeat(40), 'n'.repeat(40), { 'X-User-Id': 'u'.repeat(40) }];
      await json(await demo.post('/resources', { data: { id, name } }), 201);
      await json(await demo.post('/bookings', { headers: user, data: { ...slot, resource_id: id } }), 201);
      const mine = await json(await demo.get('/me/bookings', { headers: user }), 200);
      expect(mine[0].resource_name).toBe(name);
    });
  });

  test.describe('caps', () => {
    test('at most 50 resources', async () => {
      expect(await addResources(demo, 'cap', 50)).toEqual([...Array(46).fill(201), ...Array(4).fill(409)]);
      expect((await get(demo, '/resources')).total_length).toBe(50);
      const more = { data: { id: 'one-more', name: 'c' } };
      expect((await json(await demo.post('/resources', more), 409)).detail).toContain('50');
      await demo.delete('/resources/cap-0');
      await json(await demo.post('/resources', more), 201);
    });

    test('at most 2000 bookings, even at the same time', async () => {
      test.setTimeout(180_000);
      await addResources(demo, 'cap', 46);
      const resources = (await contents(demo, '/resources', { size: 100 })).map(r => r.id);
      expect(resources).toHaveLength(50);
      // 50 resources x 40 quarter hours of Wednesday 2027-02-03 = 2000 slots; 4 demo bookings already exist.
      const quarter = (q: number) =>
        `2027-02-03T${String(8 + Math.floor(q / 4)).padStart(2, '0')}:${String((q % 4) * 15).padStart(2, '0')}`;
      const slots = resources.flatMap(id => Array.from({ length: 40 }, (_, q) => [id, quarter(q), quarter(q + 1)]));
      let last!: APIResponse;
      for (let i = 0; i < slots.length; i += 200) {
        const replies = await Promise.all(slots.slice(i, i + 200).map(([id, start, end]) => book(demo, id, start, end)));
        last = replies.at(-1)!;
      }
      expect((await get(demo, '/bookings', { size: 1 })).total_length).toBe(2000);
      expect((await json(last, 409)).detail).toContain('2000');
      const [some] = await contents(demo, '/bookings', { size: 1 });
      expect((await demo.delete(`/bookings/${some.id}`)).status()).toBe(204);
      await json(await book(demo, some.resource_id, some.start, some.end), 201);
      expect((await book(demo, 'room-a', '2027-02-04T08:00', '2027-02-04T09:00')).status()).toBe(409);
    });

    test('the log keeps the newest 20000 entries', async () => {
      test.setTimeout(300_000);
      for (let i = 0; i < 20_000; i += 500) {
        await Promise.all(Array.from({ length: 500 }, (_, j) =>
          demo.patch('/resources/room-a', { data: { name: `n${i + j}` } })));
      }
      const logs = await get(demo, '/logs', { size: 100 });
      expect(logs.total_length).toBe(20_000);
      expect((await get(demo, '/logs', { type: 'resource.added' })).total_length).toBe(0);
      const oldest = (await contents(demo, '/logs', { size: 100, page: logs.total_pages })).at(-1);
      expect([oldest.type, oldest.before_name]).toEqual(['resource.renamed', 'Room A']);
      await json(await demo.post('/holidays', { data: { date: '2026-12-10', name: 'h' } }), 201);
      const newest = await get(demo, '/logs', { size: 1 });
      expect(newest.total_length).toBe(20_000);
      expect(newest.contents[0].type).toBe('holiday.added');
      await json(await demo.post('/demo/reset'), 200);
      expect((await get(demo, '/logs', { type: 'resource.renamed' })).total_length).toBe(0);
    });
  });

  // Last in this file: it moves the next daily reset on. The first hook moved the clock past 2099-01-01 04:00, so the
  // next one is due 2099-01-02 04:00 (America/Chicago, the demo timezone).
  test('the daily reset runs at 4:00 in Chicago and not before', async () => {
    test.setTimeout(120_000);
    await setNow(demo, '2099-01-02T03:45');
    await json(await demo.post('/resources', { data: { id: 'marker', name: 'm' } }), 201);
    await sleep(DAILY_CHECK_MS + 2000);
    expect((await demo.get('/resources/marker/closures')).status(), 'reset before 04:00').toBe(200);

    await setNow(demo, '2099-01-02T04:00');
    await expectDailyReset(demo, '2099-01-02T04:00');
    expect((await demo.get('/resources/marker/closures')).status()).toBe(404);
    // Friday 2099-01-02: the bookings are on the next open days, Monday and Tuesday.
    expect(await bookedDays(demo)).toEqual(['2099-01-05', '2099-01-06']);
  });
});
