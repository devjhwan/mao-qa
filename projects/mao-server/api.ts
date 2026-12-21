/**
 * HTTP helpers for mao-server's Playwright specs. The server has no screens: specs call its REST API and its MCP
 * endpoint with Playwright's request context. The admin token is the one project.toml gives the server.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, request, type APIRequestContext, type APIResponse } from '@playwright/test';

const toml = readFileSync(join(__dirname, 'project.toml'), 'utf8');
export const ADMIN_TOKEN = /^Authorization\s*=\s*"Bearer ([^"]+)"/m.exec(toml)![1];

let counter = 0;
/** A name no other test (or Playwright project, or run) uses. */
export function unique(prefix: string): string {
  counter += 1;
  return `${prefix}-${process.pid}-${Date.now().toString(36)}-${counter}`;
}

/** A request context with the given bearer token, or none. */
export function client(token: string | null = ADMIN_TOKEN): Promise<APIRequestContext> {
  return request.newContext({
    baseURL: process.env.QA_BASE_URL,
    extraHTTPHeaders: token === null ? {} : { Authorization: `Bearer ${token}` },
  });
}

export async function json(r: APIResponse, status: number): Promise<any> {
  expect(r.status(), await r.text()).toBe(status);
  return r.json();
}

/** An error answer: its status and error code. */
export async function error(r: APIResponse): Promise<[number, string]> {
  const body = await r.json().catch(() => ({}));
  return [r.status(), body?.error?.code];
}

/** A new project (no GitHub behind it: the server never starts its jobs) and a function registering a job in it. */
export async function lab(api: APIRequestContext) {
  const id = unique('qa');
  await json(await api.post('/projects', { data: { id, name: 'QA', repo: `me/${id}`, routine_id: 'trig_1' } }), 201);
  return {
    id,
    job: async (): Promise<number> =>
      (await json(await api.post('/jobs', { data: { project_id: id, title: 'T', request: 'R', criteria: ['c'] } }), 201)).id,
    result: async (jobId: number) =>
      (await json(await api.get(`/projects/${id}/results`), 200)).find((row: any) => row.id === jobId),
  };
}

/** Calls an MCP tool; returns the JSON-RPC result ({content, isError?}). */
export async function mcp(api: APIRequestContext, name: string, args: object): Promise<any> {
  const r = await api.post('/mcp', { data: { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } } });
  return (await json(r, 200)).result;
}

export async function tools(api: APIRequestContext): Promise<Record<string, any>> {
  const r = await api.post('/mcp', { data: { jsonrpc: '2.0', id: 1, method: 'tools/list' } });
  return Object.fromEntries((await json(r, 200)).result.tools.map((t: any) => [t.name, t]));
}
