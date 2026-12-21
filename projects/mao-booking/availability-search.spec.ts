/**
 * Availability search (job 86, issue #14): GET /availability (rooms free for a whole span), the multi-day form of
 * GET /resources/{id}/availability, and the name filter q on GET /resources and GET /availability.
 *
 * Default settings: Monday to Friday 08:00-18:00, closed at weekends and on holidays, no booking window.
 * The clock is fixed at Tuesday 2026-12-01 10:07 unless a test moves it.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { addResource, apiOnly, book, client, fresh, json, MAIN_INSTANCE, patchSettings, setNow } from './api';

apiOnly();

const NOW = '2026-12-01T10:07';
let api: APIRequestContext;
let anonymous: APIRequestContext;
test.beforeAll(async () => { api = await client(); anonymous = await client(false); });
test.afterAll(async () => { await api.dispose(); await anonymous.dispose(); });
test.beforeEach(async () => { await fresh(api, NOW); });

const PAGE_KEYS = ['content_length', 'contents', 'page', 'reason', 'size', 'total_length', 'total_pages'];

async function free(params: Record<string, string | number>, http = api): Promise<any> {
  return json(await http.get('/availability', { params }), 200);
}

async function freeIds(start: string, end: string, extra: Record<string, string | number> = {}): Promise<string[]> {
  const body = await free({ start, end, ...extra });
  expect(body.reason).toBeNull();
  return body.contents.map((r: any) => r.id);
}

async function days(id: string, from: string, to: string): Promise<any[]> {
  return (await json(await api.get(`/resources/${id}/availability`, { params: { from, to } }), 200)).days;
}

async function oneDay(id: string, date: string): Promise<any> {
  return json(await api.get(`/resources/${id}/availability`, { params: { date } }), 200);
}

test.describe('GET /availability', { lock: MAIN_INSTANCE }, () => {
  test('a room is free unless a booking or a closure overlaps the span; touching ends do not overlap', async () => {
    for (const id of ['booked', 'closed', 'idle']) await addResource(api, id, id);
    await json(await book(api, 'booked', '2026-12-02T09:00', '2026-12-02T10:00'), 201);
    await json(await api.post('/resources/closed/closures',
      { data: { start: '2026-12-02T11:00', end: '2026-12-02T12:00', reason: 'paint' } }), 201);

    expect(await freeIds('2026-12-02T08:00', '2026-12-02T09:00')).toEqual(['booked', 'closed', 'idle']);
    expect(await freeIds('2026-12-02T09:45', '2026-12-02T10:15')).toEqual(['closed', 'idle']);
    expect(await freeIds('2026-12-02T10:00', '2026-12-02T11:00')).toEqual(['booked', 'closed', 'idle']);
    expect(await freeIds('2026-12-02T11:45', '2026-12-02T13:00')).toEqual(['booked', 'idle']);
    expect(await freeIds('2026-12-02T08:00', '2026-12-02T18:00')).toEqual(['idle']);
  });

  test('a closure spanning several dates blocks every date it covers', async () => {
    await addResource(api, 'room', 'Room');
    await json(await api.post('/resources/room/closures',
      { data: { start: '2026-12-02T17:00', end: '2026-12-04T09:00', reason: 'works' } }), 201);
    expect(await freeIds('2026-12-02T16:00', '2026-12-02T17:00')).toEqual(['room']);
    expect(await freeIds('2026-12-03T12:00', '2026-12-03T13:00')).toEqual([]);
    expect(await freeIds('2026-12-04T08:45', '2026-12-04T09:15')).toEqual([]);
    expect(await freeIds('2026-12-04T09:00', '2026-12-04T10:00')).toEqual(['room']);
  });

  test('the answer follows bookings as they are made, cancelled and ended, and resources as they are deleted', async () => {
    await addResource(api, 'room', 'Room');
    await addResource(api, 'gone', 'Gone');
    const created = await json(await book(api, 'room', '2026-12-01T11:00', '2026-12-01T12:00'), 201);
    expect(await freeIds('2026-12-01T11:30', '2026-12-01T12:30')).toEqual(['gone']);

    await json(await api.delete('/resources/gone'), 200);
    expect(await freeIds('2026-12-01T11:30', '2026-12-01T12:30')).toEqual([]);

    expect((await api.delete(`/bookings/${created.id}`)).status()).toBe(204);
    expect(await freeIds('2026-12-01T11:30', '2026-12-01T12:30')).toEqual(['room']);

    // A free room found here can be booked for that span; afterwards it is no longer free.
    await json(await book(api, 'room', '2026-12-01T13:00', '2026-12-01T14:00'), 201);
    expect(await freeIds('2026-12-01T13:00', '2026-12-01T14:00')).toEqual([]);
    // Once the booking has ended the clock has passed the span too: only later spans are asked.
    await setNow(api, '2026-12-01T14:00');
    expect(await freeIds('2026-12-01T14:00', '2026-12-01T15:00')).toEqual(['room']);
  });

  test('items are {id, name}, ordered by name then id, paginated like the other lists', async () => {
    for (const [id, name] of [['c3', 'Cedar'], ['a2', 'Alder'], ['b1', 'Birch'], ['a1', 'Alder'], ['d1', 'Elm']]) {
      await addResource(api, id, name);
    }
    const span = { start: '2026-12-02T10:00', end: '2026-12-02T11:00' };
    const all = await free(span);
    expect(Object.keys(all).sort()).toEqual(PAGE_KEYS);
    expect(all.contents).toEqual([
      { id: 'a1', name: 'Alder' }, { id: 'a2', name: 'Alder' }, { id: 'b1', name: 'Birch' },
      { id: 'c3', name: 'Cedar' }, { id: 'd1', name: 'Elm' },
    ]);
    expect(all).toMatchObject({ page: 1, size: 20, content_length: 5, total_length: 5, total_pages: 1, reason: null });

    const pages = [];
    for (const page of [1, 2, 3]) pages.push(await free({ ...span, size: 2, page }));
    expect(pages.map(p => p.contents.map((r: any) => r.id))).toEqual([['a1', 'a2'], ['b1', 'c3'], ['d1']]);
    expect(pages.map(p => [p.page, p.size, p.content_length, p.total_length, p.total_pages]))
      .toEqual([[1, 2, 2, 5, 3], [2, 2, 2, 5, 3], [3, 2, 1, 5, 3]]);
    const beyond = await free({ ...span, size: 2, page: 4 });
    expect(beyond).toMatchObject({ contents: [], content_length: 0, total_length: 5, total_pages: 3 });

    // The pagination parameters are checked as on the other lists.
    for (const bad of [{ page: 0 }, { size: 0 }, { size: 101 }, { page: 'x' }] as Record<string, string | number>[]) {
      const lists = await api.get('/resources', { params: bad });
      const r = await api.get('/availability', { params: { ...span, ...bad } });
      expect([r.status(), await r.json()]).toEqual([lists.status(), await lists.json()]);
      expect(r.status()).toBe(400);
    }
  });

  test('a span breaking a facility rule gives no rooms and the reason POST /bookings gives', async () => {
    await addResource(api, 'room', 'Room');
    await patchSettings(api, { booking_window: { unit: 'day', amount: 10 } });
    await json(await api.post('/holidays', { data: { date: '2026-12-03', name: 'Founders' } }), 201);
    const cases: [string, string, string][] = [
      ['2026-12-01T10:00', '2026-12-01T11:00', 'start has already passed'],
      ['2026-11-30T10:00', '2026-11-30T11:00', 'start has already passed'],
      ['2026-12-02T07:00', '2026-12-02T09:00', 'booking must lie within one operating interval'],
      ['2026-12-02T17:00', '2026-12-02T19:00', 'booking must lie within one operating interval'],
      ['2026-12-05T10:00', '2026-12-05T11:00', 'booking must lie within one operating interval'], // Saturday
      ['2026-12-03T10:00', '2026-12-03T11:00', 'booking must lie within one operating interval'], // holiday
      ['2026-12-14T10:00', '2026-12-14T11:00', 'date is beyond the booking window'],
    ];
    for (const [start, end, reason] of cases) {
      const body = await free({ start, end });
      expect(body, `${start}-${end}`).toMatchObject({ contents: [], content_length: 0, total_length: 0, total_pages: 0, reason });
      const booking = await book(api, 'room', start, end);
      expect([booking.status(), (await booking.json()).detail]).toEqual([400, reason]);
    }
    // The last date of the window, the first slot not yet started, and a date override are bookable.
    await patchSettings(api, { date_overrides: { '2026-12-05': [['10:00', '12:00']] } });
    for (const [start, end] of [['2026-12-11T17:00', '2026-12-11T18:00'], ['2026-12-01T10:15', '2026-12-01T10:30'],
      ['2026-12-05T10:00', '2026-12-05T12:00']]) {
      expect(await freeIds(start, end), `${start}-${end}`).toEqual(['room']);
    }
  });

  test('missing or malformed start and end are 400, malformed ones with the message POST /bookings gives', async () => {
    await addResource(api, 'room', 'Room');
    const cases: Record<string, string>[] = [
      {}, { start: '2026-12-02T10:00' }, { end: '2026-12-02T11:00' },
      { start: '', end: '' }, { start: 'tomorrow', end: '2026-12-02T11:00' },
      { start: '2026-12-02 10:00', end: '2026-12-02T11:00' }, { start: '2026-12-02T10:00:00', end: '2026-12-02T11:00' },
      { start: '2026-12-02T10:05', end: '2026-12-02T11:00' }, { start: '2026-12-02T10:00', end: '2026-12-02T11:10' },
      { start: '2026-12-02T11:00', end: '2026-12-02T11:00' }, { start: '2026-12-02T12:00', end: '2026-12-02T11:00' },
      { start: '2026-12-02T17:00', end: '2026-12-03T09:00' }, { start: '2026-02-30T10:00', end: '2026-02-30T11:00' },
      { start: '2026-12-02T24:00', end: '2026-12-02T24:15' },
    ];
    for (const span of cases) {
      const r = await api.get('/availability', { params: span });
      const booking = await api.post('/bookings', { data: { resource_id: 'room', ...span } });
      expect(r.status(), JSON.stringify(span)).toBe(400);
      expect(booking.status(), JSON.stringify(span)).toBe(400);
      // A missing field has its own message in a JSON body; a present but malformed value has the same one.
      if ('start' in span && 'end' in span) {
        expect((await r.json()).detail, JSON.stringify(span)).toBe((await booking.json()).detail);
      }
    }
    expect((await json(await api.get('/bookings'), 200)).total_length).toBe(0);
  });

  test('needs no auth, like the other reads', async () => {
    await addResource(api, 'room', 'Room');
    const body = await free({ start: '2026-12-02T10:00', end: '2026-12-02T11:00' }, anonymous);
    expect(body.contents).toEqual([{ id: 'room', name: 'Room' }]);
  });
});

test.describe('the name filter q', { lock: MAIN_INSTANCE }, () => {
  test.beforeEach(async () => {
    for (const [id, name] of [['r1', 'Room A'], ['r2', 'Board ROOM'], ['r3', 'Ärger Hall'], ['r4', 'Focus booth'],
      ['r5', '100% Quiet'], ['r6', 'Mushroom_lab']]) {
      await addResource(api, id, name);
    }
  });

  const cases: [string, string[]][] = [
    ['room', ['r1', 'r2', 'r6']], ['ROOM', ['r1', 'r2', 'r6']], ['oom a', ['r1']], ['äRGER', ['r3']],
    ['booth', ['r4']], ['%', ['r5']], ['_', ['r6']], ['m_l', ['r6']], ['o%', []], ['nothing', []],
  ];

  test('GET /resources?q= keeps rooms whose name contains q, ignoring case, matching wildcards literally', async () => {
    const all = await json(await api.get('/resources'), 200);
    expect(all.contents.map((r: any) => r.id)).toEqual(['r1', 'r2', 'r3', 'r4', 'r5', 'r6']);
    for (const [q, ids] of cases) {
      const body = await json(await api.get('/resources', { params: { q } }), 200);
      expect(body.contents.map((r: any) => r.id), q).toEqual(ids);
      expect(body.total_length, q).toBe(ids.length);
    }
    const paged = await json(await anonymous.get('/resources', { params: { q: 'room', size: 2, page: 2 } }), 200);
    expect(paged).toMatchObject({ contents: [{ id: 'r6', name: 'Mushroom_lab' }], total_length: 3, total_pages: 2 });
  });

  test('GET /availability?q= applies the same matching to the free rooms only', async () => {
    await json(await book(api, 'r2', '2026-12-02T10:00', '2026-12-02T11:00'), 201);
    const span = { start: '2026-12-02T10:00', end: '2026-12-02T11:00' };
    for (const [q, ids] of cases) {
      const expected = (await json(await api.get('/resources', { params: { q, size: 100 } }), 200)).contents
        .filter((r: any) => r.id !== 'r2').sort((a: any, b: any) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
      expect(expected.map((r: any) => r.id).sort(), q).toEqual(ids.filter(id => id !== 'r2'));
      const body = await free({ ...span, q });
      expect(body.contents, q).toEqual(expected);
      expect(body.reason, q).toBeNull();
    }
    // A span breaking a rule keeps its reason whatever q is.
    expect(await free({ start: '2026-12-05T10:00', end: '2026-12-05T11:00', q: 'room' }))
      .toMatchObject({ contents: [], total_length: 0, reason: 'booking must lie within one operating interval' });
  });
});

test.describe('GET /resources/{id}/availability?from=&to=', { lock: MAIN_INSTANCE }, () => {
  test.beforeEach(async () => { await addResource(api, 'room', 'Room'); });

  test('every date in order, each exactly as ?date= gives it: holiday, closures, bookings, now and the window', async () => {
    await patchSettings(api, { booking_window: { unit: 'day', amount: 10 }, date_overrides: { '2026-12-05': [['10:00', '12:00']] } });
    await json(await api.post('/holidays', { data: { date: '2026-12-03', name: 'Founders' } }), 201);
    await json(await book(api, 'room', '2026-12-02T09:00', '2026-12-02T10:00'), 201);
    await json(await api.post('/resources/room/closures',
      { data: { start: '2026-12-04T17:00', end: '2026-12-07T09:00', reason: 'works' } }), 201);

    const got = await days('room', '2026-11-29', '2026-12-13');
    expect(got.map(d => d.date)).toEqual(Array.from({ length: 15 }, (_, i) =>
      new Date(Date.UTC(2026, 10, 29 + i)).toISOString().slice(0, 10)));
    for (const day of got) {
      expect(Object.keys(day).sort()).toEqual(['date', 'free']);
      expect(day, day.date).toEqual(await oneDay('room', day.date));
    }
    const by = Object.fromEntries(got.map(d => [d.date, d.free]));
    expect(by['2026-11-30']).toEqual([]);                                    // past
    expect(by['2026-12-01']).toEqual([['10:15', '18:00']]);                  // today's past part removed
    expect(by['2026-12-02']).toEqual([['08:00', '09:00'], ['10:00', '18:00']]);
    expect(by['2026-12-03']).toEqual([]);                                    // holiday
    expect(by['2026-12-04']).toEqual([['08:00', '17:00']]);                  // closure starts
    expect(by['2026-12-05']).toEqual([]);                                    // override, but closed all day
    expect(by['2026-12-07']).toEqual([['09:00', '18:00']]);                  // closure ends
    expect(by['2026-12-11']).toEqual([['08:00', '18:00']]);                  // last date of the window
    expect(by['2026-12-12']).toEqual([]);
  });

  test('dates past the booking window are empty even on working days', async () => {
    await patchSettings(api, { booking_window: { unit: 'week', amount: 1 } });
    const got = await days('room', '2026-12-07', '2026-12-10');
    expect(got.map(d => [d.date, d.free])).toEqual([
      ['2026-12-07', [['08:00', '18:00']]], ['2026-12-08', [['08:00', '18:00']]],
      ['2026-12-09', []], ['2026-12-10', []],
    ]);
  });

  test('a booking made or cancelled shows in the range at once', async () => {
    const b = await json(await book(api, 'room', '2026-12-08T12:00', '2026-12-08T13:00'), 201);
    expect((await days('room', '2026-12-08', '2026-12-08'))[0].free).toEqual([['08:00', '12:00'], ['13:00', '18:00']]);
    expect((await api.delete(`/bookings/${b.id}`)).status()).toBe(204);
    expect((await days('room', '2026-12-08', '2026-12-08'))[0].free).toEqual([['08:00', '18:00']]);
  });

  test('at most 31 dates, from not after to', async () => {
    expect(await days('room', '2026-12-01', '2026-12-31')).toHaveLength(31);
    expect(await days('room', '2027-02-01', '2027-03-03')).toHaveLength(31);
    expect(await days('room', '2026-12-09', '2026-12-09')).toEqual([await oneDay('room', '2026-12-09')]);
    expect(await days('room', '9999-12-31', '9999-12-31')).toEqual([await oneDay('room', '9999-12-31')]);
    for (const [from, to] of [['2026-12-01', '2027-01-01'], ['2027-02-01', '2027-03-04'], ['2026-12-02', '2026-12-01'],
      ['2026-01-01', '2026-12-31']]) {
      expect((await api.get('/resources/room/availability', { params: { from, to } })).status(), `${from}..${to}`).toBe(400);
    }
  });

  test('date with from or to, only one of from and to, or a malformed date is 400', async () => {
    const cases: Record<string, string>[] = [
      { date: '2026-12-02', from: '2026-12-02', to: '2026-12-03' }, { date: '2026-12-02', from: '2026-12-02' },
      { date: '2026-12-02', to: '2026-12-03' }, { from: '2026-12-02' }, { to: '2026-12-03' },
      { from: '', to: '2026-12-03' }, { from: '2026-02-30', to: '2026-03-01' }, { from: '2026-12-2', to: '2026-12-03' },
      { from: '2026-12-02', to: '2026-12-03T00:00' }, {},
    ];
    for (const params of cases) {
      const r = await api.get('/resources/room/availability', { params });
      expect(r.status(), JSON.stringify(params)).toBe(400);
      expect(typeof (await r.json()).detail, JSON.stringify(params)).toBe('string');
    }
  });

  test('an unknown resource is 404, and the form needs no auth', async () => {
    for (const params of [{ from: '2026-12-02', to: '2026-12-03' }, { date: '2026-12-02' }] as Record<string, string>[]) {
      expect((await api.get('/resources/nope/availability', { params })).status()).toBe(404);
    }
    const body = await json(await anonymous.get('/resources/room/availability', { params: { from: '2026-12-02', to: '2026-12-02' } }), 200);
    expect(body).toEqual({ days: [{ date: '2026-12-02', free: [['08:00', '18:00']] }] });
  });

  test('the ?date= form keeps its shape', async () => {
    expect(await oneDay('room', '2026-12-02')).toEqual({ date: '2026-12-02', free: [['08:00', '18:00']] });
    expect(await oneDay('room', '2026-12-01')).toEqual({ date: '2026-12-01', free: [['10:15', '18:00']] });
  });
});

test.describe('OpenAPI description', { lock: MAIN_INSTANCE }, () => {
  /** Whether the operation declares the query parameter, or at least names it in its description. */
  async function documents(path: string, name: string): Promise<boolean> {
    const doc = await json(await anonymous.get('/openapi.json'), 200);
    const op = doc.paths?.[path]?.get;
    if (!op) return false;
    if ((op.parameters ?? []).some((p: any) => p.in === 'query' && p.name === name)) return true;
    return new RegExp(`\\b${name}\\b`).test(`${op.summary ?? ''} ${op.description ?? ''}`);
  }

  test('describes the new query parameters of the new and changed endpoints', async () => {
    const missing = [];
    for (const [path, names] of [
      ['/availability', ['start', 'end', 'q']],
      ['/resources', ['q']],
      ['/resources/{resource_id}/availability', ['from', 'to']],
    ] as const) {
      for (const name of names) if (!(await documents(path, name))) missing.push(`${path} ${name}`);
    }
    expect(missing, 'the request asks the OpenAPI description to be updated for the new parameters').toEqual([]);
  });
});
