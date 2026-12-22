/**
 * Writes qa-result.json from the parts of a QA run, or with only a setup error for a run that stopped before any
 * part could be written. qa.yml runs it with node, which strips the types itself:
 *
 *     node shared/merge-result.ts --out PATH --project ID --sha SHA --part playwright=PATH --part schemathesis=PATH
 *     node shared/merge-result.ts --out PATH --project ID --sha SHA --setup-error REASON
 */
import { parseArgs } from 'node:util';
import { build, merge, read, write } from './result.ts';

const { values } = parseArgs({
  options: {
    out: { type: 'string' },
    project: { type: 'string' },
    sha: { type: 'string' },
    'setup-error': { type: 'string' },
    part: { type: 'string', multiple: true },
  },
});
const { out, project, sha, 'setup-error': setupError, part: parts } = values;
if (out === undefined || project === undefined || sha === undefined) {
  throw new Error('--out, --project and --sha are required');
}
if ((setupError === undefined) === (parts === undefined)) {
  throw new Error('give either --setup-error or --part');
}

function namedPart(value: string) {
  const [, name, path] = /^([^=]+)=(.+)$/.exec(value) ?? [];
  if (!name || !path) throw new Error(`expected --part NAME=PATH, got '${value}'`);
  return [name, read(path)] as const;
}

write(out, parts === undefined
  ? build(project, sha, {}, [], setupError!)
  : merge(project, sha, Object.fromEntries(parts.map(namedPart))));
