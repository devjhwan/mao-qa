/**
 * HTTP helpers for mao-server's Playwright specs. The server has no screens: specs call its REST API and its MCP
 * endpoint with Playwright's request context. The admin token is the one project.toml gives the server.
 */
import { createHash } from 'node:crypto';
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

/**
 * A request context with the given bearer token, or none. `urlVariable` names the instance: QA_BASE_URL is the main
 * one, the others are those of project.toml's [instances.<name>] (QA_BASE_URL_QUIET, QA_BASE_URL_UNREACHABLE).
 */
export function client(token: string | null = ADMIN_TOKEN, urlVariable = 'QA_BASE_URL'): Promise<APIRequestContext> {
  return request.newContext({
    baseURL: process.env[urlVariable],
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

/** JSON text to send as it is, for a number JavaScript would write differently (1.0). */
export function raw(text: string): unknown {
  return (JSON as any).rawJSON(text); // Node has it; TypeScript's lib does not declare it yet
}

/** Request options with a JSON body in which bigints are written as integers, all digits kept. */
export function exactJson(value: unknown): { data: Buffer; headers: Record<string, string> } {
  const text = JSON.stringify(value, (_key, v) => (typeof v === 'bigint' ? raw(String(v)) : v));
  return { data: Buffer.from(text), headers: { 'Content-Type': 'application/json' } };
}

/** The strong ETag of a body: its quoted SHA-256. */
export function tag(body: Buffer | string): string {
  return `"${createHash('sha256').update(body).digest('hex')}"`;
}

/** A client with a new token of the scope. */
export async function scoped(api: APIRequestContext, scope: string): Promise<APIRequestContext> {
  return client((await json(await api.post('/auth/tokens', { data: { name: unique('t'), scope } }), 201)).token);
}

/** A new project (no GitHub behind it: the server never starts its jobs); returns its id. */
export async function newProject(api: APIRequestContext): Promise<string> {
  const id = unique('qa');
  await json(await api.post('/projects', { data: { id, name: 'QA', repo: `me/${id}`, routine_id: 'trig_1' } }), 201);
  return id;
}

/** A new job in the project; returns its id. */
export async function newJob(api: APIRequestContext, projectId: string, extra: object = {}): Promise<number> {
  const data = { project_id: projectId, title: 'T', request: 'R', criteria: ['c'], ...extra };
  return (await json(await api.post('/jobs', { data }), 201)).id;
}

/** A new issue of the projects; returns its id. */
export async function newIssue(api: APIRequestContext, projectIds: string[], extra: object = {}): Promise<number> {
  const data = { project_ids: projectIds, title: 'I', body: 'B', ...extra };
  return (await json(await api.post('/issues', { data }), 201)).id;
}

/** A new project with functions registering a job in it and reading a job's row of its results. */
export async function lab(api: APIRequestContext) {
  const id = await newProject(api);
  return {
    id,
    job: () => newJob(api, id),
    result: async (jobId: number) =>
      (await json(await api.get(`/projects/${id}/results`), 200)).find((row: any) => row.id === jobId),
  };
}

/** Calls an MCP tool; returns the JSON-RPC result ({content, isError?}). */
export async function mcp(api: APIRequestContext, name: string, args: object): Promise<any> {
  const r = await api.post('/mcp', exactJson({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } }));
  return (await json(r, 200)).result;
}

/** Calls an MCP tool that must succeed; returns its JSON answer. */
export async function mcpJson(api: APIRequestContext, name: string, args: object): Promise<any> {
  const out = await mcp(api, name, args);
  expect(out.isError, JSON.stringify(out)).toBeFalsy();
  return JSON.parse(out.content[0].text);
}

/** Calls an MCP tool that must fail; returns its message. */
export async function mcpError(api: APIRequestContext, name: string, args: object): Promise<string> {
  const out = await mcp(api, name, args);
  expect(out.isError, JSON.stringify(out)).toBe(true);
  return out.content[0].text;
}

export async function tools(api: APIRequestContext): Promise<Record<string, any>> {
  const r = await api.post('/mcp', { data: { jsonrpc: '2.0', id: 1, method: 'tools/list' } });
  return Object.fromEntries((await json(r, 200)).result.tools.map((t: any) => [t.name, t]));
}
