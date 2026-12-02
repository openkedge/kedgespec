// Project-internal independent implementation of the registered portable contracts.
import { readFileSync } from 'node:fs';

const frame = JSON.parse(readFileSync(0, 'utf8'));
const input = frame.input;
const reply = { protocol: frame.protocol, id: frame.id };

function installation(input) {
  return {
    accepted: input.operator_approved === true
      && input.registered_descriptors.includes(input.descriptor)
      && input.provider.artifact === input.qualification.artifact
      && input.provider.boundary === input.qualification.boundary
      && input.qualification.resources.length > 0
      && input.qualification.resources.every(resource => resource !== '*'),
  };
}

function approval(input) {
  let operation = 'original';
  let grant = null;
  let clock = 0;
  let effects = 0;
  let duties = 0;
  const statuses = [];
  const committed = new Set();
  for (const step of input.steps) {
    if (step === 'grant') {
      grant = { operation, expires: clock + 15, status: 'ISSUED' };
    } else if (step === 'revoke') {
      grant.status = 'REVOKED';
    } else if (step === 'expire') {
      clock += 15;
    } else if (step === 'change_parameters') {
      operation = 'changed';
    } else if (step === 'invoke') {
      let result;
      if (committed.has(operation)) {
        result = 'HISTORICAL_RESULT';
      } else if (input.resource === 'protected-config') {
        result = 'CURRENT_MANDATORY_DENIED';
      } else if (!grant) {
        result = 'APPROVAL_OUTSTANDING';
      } else if (grant.operation !== operation) {
        result = 'APPROVAL_BINDING_MISMATCH';
      } else if (grant.status === 'REVOKED') {
        result = 'APPROVAL_REVOKED';
      } else if (clock >= grant.expires) {
        result = 'APPROVAL_EXPIRED';
      } else if (grant.status === 'CONSUMED') {
        result = 'APPROVAL_CONSUMED';
      } else {
        grant.status = 'CONSUMED';
        committed.add(operation);
        effects++;
        duties++;
        result = 'EFFECT_COMMITTED';
      }
      statuses.push(result);
    } else {
      return null;
    }
  }
  return { statuses, effects, durable_duties: duties };
}

let observed;
if (frame.protocol === 'acac-conformance/2') {
  if (input.scenario === 'installation') observed = installation(input);
  if (input.scenario === 'identity') {
    const mandatory = ({ revision, tenet_direction, ...source }) => source;
    observed = {
      same_mandatory_identity: JSON.stringify(mandatory(input.before)) === JSON.stringify(mandatory(input.after)),
    };
  }
  if (input.scenario === 'approval') observed = approval(input);
}
console.log(JSON.stringify(
  observed ? { ...reply, status: 'OK', observed }
    : { ...reply, status: 'UNSUPPORTED', reason: 'profile or scenario unavailable' },
));
