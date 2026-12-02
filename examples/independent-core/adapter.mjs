// Independent interpreter for the published acac-portable/0.1 snapshot contract.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const conjunction = (...values) =>
  values.includes(false) ? false : values.every(value => value === true) ? true : undefined;

function fact(name, observations) {
  return name === undefined ? true : observations[name];
}

function authorize(rules, observations, action) {
  const mandatory = rules.filter(rule => rule.modality !== "SHOULD" && rule.modality !== "SHOULD NOT");
  const relevant = mandatory.filter(rule => rule.actions.includes(action.type));
  const grants = [];
  const breaches = [];
  const requirements = new Set();
  for (const rule of relevant) {
    const active = fact(rule.when, observations);
    if (rule.modality === "MAY") {
      grants.push(active);
    } else {
      let condition = fact(rule.condition, observations);
      if (rule.modality === "MUST" && condition !== undefined) condition = !condition;
      breaches.push(conjunction(active, condition));
    }
    if (active !== false) {
      for (const requirement of rule.requirements ?? []) requirements.add(requirement.id);
    }
  }
  const authorization = breaches.includes(true) || grants.every(value => value === false)
    ? "DENIED"
    : grants.includes(true) && breaches.every(value => value === false)
      ? "PERMITTED"
      : "UNKNOWN";
  return {
    authorization, justification: relevant.map(rule => rule.id).sort(),
    outstanding_requirements: [...requirements].sort(),
  };
}

function preference(rules, observations, left, right) {
  const directions = new Set();
  let unresolved = false;
  for (const rule of rules) {
    if (rule.modality !== "SHOULD" && rule.modality !== "SHOULD NOT") continue;
    const forward = rule.prefer === left.type && rule.over === right.type;
    const reverse = rule.prefer === right.type && rule.over === left.type;
    if (!forward && !reverse) continue;
    const value = fact(rule.when, observations);
    if (value === undefined) unresolved = true;
    if (value === true) {
      directions.add(forward === (rule.modality === "SHOULD") ? "LEFT_PREFERRED" : "RIGHT_PREFERRED");
    }
  }
  if (directions.size > 1) return "CONFLICT";
  if (unresolved) return "UNKNOWN";
  return directions.values().next().value ?? "INCOMPARABLE";
}

export function snapshot(input) {
  const { declaration, candidate, alternative } = input;
  const observations = Object.assign(Object.create(null), input.observations);
  const known = new Set(declaration.facts);
  const modalities = new Set(["MAY", "MUST", "MUST NOT", "SHOULD", "SHOULD NOT"]);
  for (const rule of declaration.rules) {
    if (!modalities.has(rule.modality)) throw new Error("unsupported modality");
    for (const condition of [rule.when, rule.condition]) {
      if (condition !== undefined && !known.has(condition)) throw new Error("unsupported predicate");
    }
  }
  if (Object.entries(observations).some(([name, value]) => !known.has(name) || typeof value !== "boolean")) {
    return { authorization: "INVALID_EVIDENCE" };
  }
  const rules = declaration.rules;
  const result = authorize(rules, observations, candidate);
  if (alternative) {
    result.alternative_authorization = authorize(rules, observations, alternative).authorization;
    result.preference = preference(rules, observations, candidate, alternative);
  }
  if (input.compare_without_tenets) {
    result.without_tenets = authorize(
      rules.filter(rule => !rule.modality.startsWith("SHOULD")), observations, candidate,
    ).authorization;
  }
  return result;
}

function project(input) {
  const snapshotControl = input.providers.some(provider =>
    provider.plane === "control" && provider.domain === "boolean-snapshot"
    && provider.capabilities.includes("snapshot-authorization"),
  );
  const unsupported_requirements = input.requirements.map(requirement => requirement.id).sort();
  return { deployment_ready: snapshotControl && unsupported_requirements.length === 0, unsupported_requirements };
}

function projection(declaration) {
  const gateway = [];
  const guidance = [];
  for (const rule of declaration.rules) {
    if (["MAY", "MUST", "MUST NOT"].includes(rule.modality)) gateway.push(rule);
    else if (["SHOULD", "SHOULD NOT"].includes(rule.modality)) guidance.push(rule);
    else throw new Error("unsupported projection modality");
  }
  return { gateway, guidance };
}

function compareProjection(input) {
  if (!input.providers.some(provider =>
    provider.plane === "control" && provider.domain === "boolean-snapshot"
    && provider.capabilities.includes("snapshot-authorization"))) {
    throw new Error("snapshot control unavailable");
  }
  const before = projection(input.declaration);
  const after = projection({ ...input.declaration, rules: [...input.declaration.rules, input.change] });
  return {
    gateway_decisions_preserved: JSON.stringify(before.gateway) === JSON.stringify(after.gateway),
    guidance_changed: JSON.stringify(before.guidance) !== JSON.stringify(after.guidance),
  };
}

function respond(frame) {
  if (frame.protocol === "acac-conformance/1") {
    if (frame.profile === "CORE" && frame.input?.scenario === "snapshot") {
      return { status: "OK", observed: snapshot(frame.input) };
    }
    if (frame.profile === "PROJECTION" && frame.input?.scenario === "project") {
      return { status: "OK", observed: project(frame.input) };
    }
    if (frame.profile === "PROJECTION" && frame.input?.scenario === "compare_projection") {
      return { status: "OK", observed: compareProjection(frame.input) };
    }
  }
  return { status: "UNSUPPORTED", reason: "supports CORE snapshots and Boolean snapshot PROJECTION scenarios" };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const request = JSON.parse(readFileSync(0, "utf8"));
    process.stdout.write(JSON.stringify(respond(request)));
  } catch (error) {
    process.stdout.write(JSON.stringify({ status: "UNSUPPORTED", reason: String(error.message) }));
  }
}
