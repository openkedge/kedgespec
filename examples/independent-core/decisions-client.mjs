// Independent Node client for the local advice profile. Hashes bind fixture
// content and correlate replies. Authentication requires a deployed trust policy.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { createInterface } from 'node:readline';

const protocol = 'acac-decisions/1';
const child = spawn(process.env.PYTHON ?? 'python3', [
  '-m', 'kedgespec.decisions', process.argv[2], '--unit', 'fleet', '--descriptor', 'restart_instance@1',
], { stdio: ['pipe', 'pipe', 'inherit'] });
const closed = once(child, 'close');
const replies = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
const stable = (value) => {
  if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${stable(value[key])}`).join(',')}}`;
  }
  return JSON.stringify(value);
};
const digest = value => 'sha256:' + createHash('sha256').update(stable(value)).digest('hex');
let counter = 0;
async function request(method, input) {
  const id = `node-${++counter}`;
  child.stdin.write(JSON.stringify({ protocol, id, method, ...input }) + '\n');
  const line = await replies.next();
  assert(!line.done, 'decision process closed before responding');
  const reply = JSON.parse(line.value);
  assert.equal(reply.protocol, protocol);
  assert.equal(reply.id, id);
  assert.equal(reply.method, method);
  if (reply.judgment) {
    assert.deepEqual(reply.binding, { context: input.context, operation: input.operation.binding, descriptor: input.operation.descriptor });
    assert.deepEqual(reply.judgment.binding, reply.binding);
    const { id: judgmentId, ...body } = reply.judgment;
    assert.equal(judgmentId, digest(body));
    assert.equal(reply.judgment.assurance, 'ADVISORY');
  }
  return reply;
}
try {
  assert.equal((await request('discover', { offers: ['acac-decisions/99'] })).status, 'UNSUPPORTED');
  const discovery = await request('discover', { offers: [protocol] });
  assert.equal(discovery.status, 'OK');
  const snapshot = { id: 'fixture', at: '2026-01-01T00:00:00Z', observations: [
    { id: 'unhealthy', fact: 'instance_unhealthy', value: true },
  ] };
  const input = {
    id: 'fixture-operation', descriptor: discovery.capabilities.action_descriptors[0],
    principal: 'incident', workload: 'fixture', resource: 'instance-4',
    incarnation: 'fixture', scope: 'fleet', parameters: { mode: 'graceful' },
  };
  const operation = { ...input, binding: { domain: 'kedgespec/advisory-operation/1', value: digest(input) } };
  const context = { ...discovery.context, evidence_context: digest([snapshot]) };
  const args = { context, operation, snapshot };
  const feasible = await request('feasibility', args);
  assert.equal(feasible.judgment.type, 'snapshot_feasibility');
  assert.equal(feasible.judgment.verdict, 'FEASIBLE_AT_SNAPSHOT');
  const required = await request('requirements', args);
  assert.equal(required.judgment.verdict, 'REQUIREMENTS_OUTSTANDING');
  const explanation = await request('explain', { context, operation, judgment_id: required.judgment.id });
  assert.deepEqual(explanation.judgment, required.judgment);
  const auth = await request('authorize', args);
  assert.equal(auth.status, 'UNSUPPORTED');
  console.log(JSON.stringify({ protocol, feasibility: feasible.judgment.verdict,
    requirements: required.judgment.requirements.map(row => row.kind),
    authorization: auth.status, explanation: explanation.status }));
} finally {
  child.stdin.end();
  const [code] = await closed;
  assert.equal(code, 0);
}
