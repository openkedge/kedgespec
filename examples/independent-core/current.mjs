// Independent finite semantic models. This process does not admit effects or hold authority.
import { readFileSync } from "node:fs";
import { snapshot } from "./adapter.mjs";

function choose(input) {
  const eligible = [...input.allowed].sort();
  const strict = new Map(eligible.map(key => [key, new Set()]));
  for (const [a, b] of input.edges) {
    if (!strict.has(a) || !strict.has(b) || a === b) continue;
    if (input.edges.some(([x, y]) => x === b && y === a)) continue;
    strict.get(a).add(b);
  }
  const reach = new Map();
  for (const root of eligible) {
    const discovered = new Set([root]);
    for (const node of discovered) for (const next of strict.get(node)) discovered.add(next);
    reach.set(root, discovered);
  }
  const components = [];
  const assigned = new Set();
  for (const root of eligible) {
    if (assigned.has(root)) continue;
    const component = eligible.filter(node => reach.get(root).has(node) && reach.get(node).has(root));
    components.push(component);
    for (const key of component) assigned.add(key);
  }
  const choice = components.filter(component =>
    !eligible.some(key => !component.includes(key) && component.some(x => strict.get(key).has(x))),
  ).flat().sort();
  return { eligible, choice, components };
}

function coverage({ capability }) {
  let outcome;
  if (capability.fragment !== "predicate") outcome = "UNSUPPORTED";
  else if (capability.boundary !== "commit_boundary") outcome = "INCOMPATIBLE";
  else if (capability.assurance === "UNKNOWN") outcome = "UNRESOLVED";
  else if (capability.assurance === "QUALIFIED") outcome = "COMPATIBLE_AND_QUALIFIED";
  else outcome = "STATICALLY_COMPATIBLE_UNQUALIFIED";
  return { outcome, deployment_ready: outcome === "COMPATIBLE_AND_QUALIFIED" };
}

function edge({ predicate, before, after, revalidation }) {
  const compatible = {
    immutable: state => state.binding === before.binding,
    history: state => state.records.includes("effect-a"),
    lease: state => state.time <= state.expiry - state.skew,
    revocable: state => state.epoch === before.epoch,
    reservation: state => state.active && state.accounting_epoch === before.accounting_epoch && state.held >= state.required,
    commit_revalidation: state => state.valid,
    atomic_target: state => state.valid,
  }[predicate];
  const usable = compatible(before) && compatible(after) && !["commit_revalidation", "atomic_target"].includes(predicate);
  const admitted = usable || (revalidation && (predicate === "revocable" || compatible(after)));
  return { invalidates: compatible(before) && !compatible(after), revalidation_required: !usable,
           previous_witness_usable: usable, admitted };
}

function aggregate(input) {
  const holds = new Map();
  const terminal = new Set();
  const statuses = [];
  let capacity = input.capacity;
  let credit = 0;
  const liability = () => [...holds.values()].reduce((total, hold) => total + hold.quantity, 0);
  function reduce(id) {
    credit += holds.get(id).quantity;
    holds.delete(id);
    terminal.add(id);
  }
  for (const event of input.events) {
    const { id, quantity } = event;
    const hold = holds.get(id);
    let status = "REFUSED";
    if (event.event === "capacity") {
      capacity = quantity;
      status = liability() > capacity ? "DRAINING" : "NORMAL";
    } else if (event.event === "reserve" && !terminal.has(id) && !hold &&
               Number.isSafeInteger(quantity) && quantity > 0 && liability() + quantity <= capacity) {
      holds.set(id, { quantity, phase: "RESERVED" });
      status = "RESERVED";
    } else if (event.event === "begin" && hold?.phase === "RESERVED") {
      status = hold.phase = "PENDING";
    } else if (event.event === "unknown" && hold?.phase === "PENDING") {
      status = hold.phase = "UNKNOWN";
    } else if (event.event === "commit" && ["PENDING", "UNKNOWN"].includes(hold?.phase)) {
      status = hold.phase = "COMMITTED";
    } else if (event.event === "commit" && hold?.phase === "COMMITTED") {
      status = "REPLAY";
    } else if (event.event === "release" &&
               (hold?.phase === "RESERVED" || (hold?.phase === "UNKNOWN" && event.terminal_noncommit === true))) {
      reduce(id);
      status = "RELEASED";
    } else if (event.event === "recover" && event.receipt_id === id && hold?.phase === "COMMITTED") {
      reduce(id);
      status = "RECOVERED";
    } else if (event.event === "recover" && event.receipt_id === id && terminal.has(id)) {
      status = "REPLAY";
    }
    statuses.push(status);
  }
  return { statuses, liability: liability(), capacity, credit, draining: liability() > capacity };
}

function reuse(input) {
  if (input.kind === "historical") return { status: "HISTORICAL_ONLY" };
  return { status: input.current && input.at < input.valid_until ? "REUSABLE" : "REVALIDATION_REQUIRED" };
}

const frame = JSON.parse(readFileSync(0, "utf8"));
const adapters = {
  "CORE/snapshot": snapshot, "CORE/choice": choose, "PROJECTION/coverage": coverage,
  "PRESERVATION-MODEL/edge": edge, "AGGREGATE-MODEL/reservation_trace": aggregate,
  "REUSE-MODEL/reuse": reuse,
};
const adapter = adapters[frame.profile + "/" + frame.input?.scenario];
const response = frame.protocol === "acac-conformance/2" && adapter
  ? { status: "OK", observed: adapter(frame.input) }
  : { status: "UNSUPPORTED", reason: "profile or scenario outside the independent finite model" };
process.stdout.write(JSON.stringify({ protocol: frame.protocol, id: frame.id, ...response }));
