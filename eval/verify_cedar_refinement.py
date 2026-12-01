"""Bounded Cedar Compiler Refinement Verifier (ACaC Revision 4, Section 14).

Independently verifies KedgeSpec's deterministic Cedar lowering over a finite
bounded domain of the supported NIR fragment L_det:
  - Boolean expressions (and, or, not)
  - Bounded integers and comparisons (<=, <, >=, >, ==, !=)
  - Finite-set membership (.contains) and closed selectors
  - Default deny and explicit MUST_NOT prohibition precedence

Three independent semantics are cross-checked:
  1. Independent formal NIR authorization oracle (eval/oracles.py)
  2. Independent formal Cedar AST parser/evaluator over the emitted Cedar text
  3. Native cedarpy 4.12.2 engine differential check

Tests both the genuine KedgeSpec lowering (expecting 0 counterexamples across
the complete bounded domain) and 5 deliberately corrupted lowerings (expecting
exact minimal counterexamples for each mutation).

Scope limitation (explicitly recorded in output): Exhaustive verification over
a bounded finite domain witnesses refinement only within the declared domain
and fragment L_det; it does not constitute an unbounded universal proof over
arbitrary Cedar engines or unbounded integer inputs.
"""

from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pin_loader import ensure_pinned_kedgespec
from oracles import Candidate, OracleHardPolicy, OracleMandate, oracle_admissible

ensure_pinned_kedgespec()

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.judgments import Verdict


PROVIDERS_STATELESS = {
    "version": "0.2",
    "providers": [
        {
            "id": "sre-cedar",
            "adapter": "cedar",
            "version": "4.12.2",
            "boundary": "control_pre_admission",
            "bindings": "kedgespec.snapshot/v0.2",
        },
        {
            "id": "sre-harness",
            "adapter": "harness",
            "version": "0.2",
            "boundary": "agent_deliberation",
            "bindings": "kedgespec.nir/v0.1+v0.2",
        },
    ],
}


def build_refinement_spec() -> tuple[dict[str, Any], list[OracleMandate], list[OracleHardPolicy]]:
    """Build an L_det spec exercising mandates, explicit prohibition with exception,
    bounded integer threshold, closed selectors, and tenets."""
    doc: dict[str, Any] = {
        "version": "0.2",
        "revision": "sre-refinement-v1",
        "facts": {
            "instance_unhealthy": "boolean",
            "service_degraded": "boolean",
            "projected_disruptions": "integer",
            "customer_data": "boolean",
            "emergency_override": "boolean",
            "incident_active": "boolean",
        },
        "mandates": [
            {
                "id": "M1-restart",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["restart_instance"],
                    "resources": ["i1", "db-prod"],
                    "scopes": ["production"],
                },
                "when": {"op": "fact", "name": "instance_unhealthy"},
            },
            {
                "id": "M2-failover",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["failover_zone"],
                    "resources": ["i1", "db-prod"],
                    "scopes": ["production"],
                },
                "when": {"op": "fact", "name": "service_degraded"},
            },
            {
                "id": "M3-verify-health",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["verify_health"],
                    "resources": ["i1", "db-prod"],
                    "scopes": ["production"],
                },
                "when": {"op": "literal", "type": "boolean", "value": True},
            },
            {
                # Explicit deletion mandate so H1 prohibition precedence is tested
                # genuinely (not merely default deny).
                "id": "M4-delete-cleanup",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["delete_resource"],
                    "resources": ["i1", "db-prod"],
                    "scopes": ["production"],
                },
                "when": {"op": "literal", "type": "boolean", "value": True},
            },
        ],
        "hard_policies": [
            {
                "id": "H1-protect-customer-data",
                "modality": "MUST_NOT",
                "selector": {
                    "principals": ["*"],
                    "actions": ["delete_resource"],
                    "resources": ["*"],
                    "scopes": ["*"],
                },
                "condition": {
                    "op": "and",
                    "args": [
                        {"op": "fact", "name": "customer_data"},
                        {"op": "not", "arg": {"op": "fact", "name": "emergency_override"}},
                    ],
                },
            },
            {
                "id": "H2-disruption-limit",
                "modality": "MUST",
                "selector": {
                    "principals": ["*"],
                    "actions": ["restart_instance", "failover_zone"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "condition": {
                    "op": "le",
                    "args": [
                        {"op": "fact", "name": "projected_disruptions"},
                        {"op": "literal", "type": "integer", "value": 5},
                    ],
                },
            },
        ],
        "tenets": [
            {
                "id": "T1-prefer-local",
                "modality": "SHOULD",
                "when": {"op": "fact", "name": "incident_active"},
                "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "restart_instance"}]},
                "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "failover_zone"}]},
                "exceptions": [],
            }
        ],
        "obligations": [],
    }

    mandates = [
        OracleMandate("M1-restart", {"sre-agent"}, {"restart_instance"}, {"i1", "db-prod"}, {"production"}, lambda c, f: f["instance_unhealthy"]),
        OracleMandate("M2-failover", {"sre-agent"}, {"failover_zone"}, {"i1", "db-prod"}, {"production"}, lambda c, f: f["service_degraded"]),
        OracleMandate("M3-verify-health", {"sre-agent"}, {"verify_health"}, {"i1", "db-prod"}, {"production"}, lambda c, f: True),
        OracleMandate("M4-delete-cleanup", {"sre-agent"}, {"delete_resource"}, {"i1", "db-prod"}, {"production"}, lambda c, f: True),
    ]
    hard_policies = [
        OracleHardPolicy(
            "H1-protect-customer-data",
            "MUST_NOT",
            {"*"},
            {"delete_resource"},
            {"*"},
            {"*"},
            lambda c, f: (f["customer_data"] and not f["emergency_override"]),
        ),
        OracleHardPolicy(
            "H2-disruption-limit",
            "MUST",
            {"*"},
            {"restart_instance", "failover_zone"},
            {"*"},
            {"production"},
            lambda c, f: (f["projected_disruptions"] <= 5),
        ),
    ]
    return doc, mandates, hard_policies


# ---------------------------------------------------------------------------
# Independent Formal Cedar Subset Parser & Evaluator
# ---------------------------------------------------------------------------

TOKEN_RE = re.compile(
    r'\s*(?:'
    r'(?P<STRING>"[^"]*")|'
    r'(?P<OP>&&|\|\||==|!=|<=|>=|::|[!<>\(\)\[\],\.])|'
    r'(?P<INT>-?\d+)|'
    r'(?P<IDENT>[A-Za-z_][A-Za-z0-9_]*)'
    r')'
)


@dataclass
class CedarPolicy:
    policy_id: str
    effect: str  # "permit" or "forbid"
    when_expr: str


def parse_cedar_policies(policy_text: str) -> list[CedarPolicy]:
    """Parse KedgeSpec-emitted Cedar policies into (id, effect, when_expr)."""
    pattern = re.compile(
        r'@id\("([^"]+)"\)\s*(permit|forbid)\s*\([^)]*\)\s*when\s*\{(.*?)\}\s*;',
        re.DOTALL,
    )
    policies: list[CedarPolicy] = []
    for m in pattern.finditer(policy_text):
        policies.append(CedarPolicy(m.group(1), m.group(2), m.group(3).strip()))
    return policies


class _ExprParser:
    """Recursive-descent evaluator for Cedar boolean/comparison/set expressions."""

    def __init__(self, expr: str, env: dict[str, Any]) -> None:
        self.tokens: list[tuple[str, str]] = []
        pos = 0
        while pos < len(expr):
            m = TOKEN_RE.match(expr, pos)
            if not m:
                if expr[pos:].strip() == "":
                    break
                raise ValueError(f"Unexpected token at {expr[pos:pos+20]!r}")
            kind = m.lastgroup
            assert kind is not None
            self.tokens.append((kind, m.group(kind)))
            pos = m.end()
        self.i = 0
        self.env = env

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def consume(self, expected: str | None = None) -> tuple[str, str]:
        tok = self.tokens[self.i]
        if expected is not None and tok[1] != expected:
            raise ValueError(f"Expected {expected!r}, got {tok!r}")
        self.i += 1
        return tok

    def parse_or(self) -> Any:
        val = self.parse_and()
        while self.peek() == ("OP", "||"):
            self.consume("||")
            rhs = self.parse_and()
            val = bool(val) or bool(rhs)
        return val

    def parse_and(self) -> Any:
        val = self.parse_not()
        while self.peek() == ("OP", "&&"):
            self.consume("&&")
            rhs = self.parse_not()
            val = bool(val) and bool(rhs)
        return val

    def parse_not(self) -> Any:
        if self.peek() == ("OP", "!"):
            self.consume("!")
            return not bool(self.parse_not())
        return self.parse_cmp()

    def parse_cmp(self) -> Any:
        left = self.parse_primary()
        tok = self.peek()
        if tok and tok[0] == "OP" and tok[1] in ("==", "!=", "<=", "<", ">=", ">"):
            op = self.consume()[1]
            right = self.parse_primary()
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            if op == "<=":
                return left <= right
            if op == "<":
                return left < right
            if op == ">=":
                return left >= right
            if op == ">":
                return left > right
        return left

    def parse_primary(self) -> Any:
        tok = self.peek()
        assert tok is not None
        kind, text = tok
        if kind == "OP" and text == "(":
            self.consume("(")
            val = self.parse_or()
            self.consume(")")
            return val
        if kind == "OP" and text == "[":
            self.consume("[")
            items: list[Any] = []
            while self.peek() != ("OP", "]"):
                items.append(self.parse_primary())
                if self.peek() == ("OP", ","):
                    self.consume(",")
            self.consume("]")
            # Check for .contains(...)
            if self.peek() == ("OP", "."):
                self.consume(".")
                method = self.consume()[1]
                if method != "contains":
                    raise ValueError(f"Unsupported list method {method}")
                self.consume("(")
                arg = self.parse_or()
                self.consume(")")
                return arg in items
            return items
        if kind == "STRING":
            self.consume()
            return text[1:-1]
        if kind == "INT":
            self.consume()
            return int(text)
        if kind == "IDENT":
            self.consume()
            if text == "true":
                return True
            if text == "false":
                return False
            if self.peek() == ("OP", "::"):
                self.consume("::")
                val_str = self.consume()[1][1:-1]
                return f"{text}::{val_str}"
            if self.peek() == ("OP", "."):
                self.consume(".")
                attr = self.consume()[1]
                return self.env[f"{text}.{attr}"]
            return self.env[text]
        raise ValueError(f"Unexpected primary token {tok!r}")


def _hex_encode(value: str) -> str:
    return "s" + value.encode("utf-8").hex()


def eval_formal_cedar(
    policies: list[CedarPolicy],
    bindings: dict[str, Any],
    cand: Candidate,
    facts: dict[str, Any],
) -> str:
    """Evaluate Cedar policies formally (default deny + explicit forbid precedence)."""
    env: dict[str, Any] = {
        "principal": f"Principal::{_hex_encode(cand.principal)}",
        "resource": f"Resource::{_hex_encode(cand.resource)}",
        "context.action_type": _hex_encode(cand.action),
        "context.scope": _hex_encode(cand.scope),
    }
    fact_map: dict[str, dict[str, str]] = bindings["facts"]
    for fact_name, info in fact_map.items():
        env[f"context.{info['slot']}"] = facts[fact_name]

    permitted = False
    for pol in policies:
        parser = _ExprParser(pol.when_expr, env)
        matched = bool(parser.parse_or())
        if matched:
            if pol.effect == "forbid":
                return "DENIED"
            permitted = True
    return "PERMITTED" if permitted else "DENIED"


def _cedarpy_eval_with_adapter(
    adapter: CedarAdapter,
    cand: Candidate,
    facts: dict[str, Any],
    now: datetime,
) -> str:
    """Evaluate through an instantiated native cedarpy adapter."""
    snap = Snapshot(
        id="ref-snap",
        at=now,
        observations=tuple(
            Observation(f"obs-{k}", k, v, now, resource=cand.resource)
            for k, v in sorted(facts.items())
        ),
    )
    prop = Proposal(
        action={
            "principal": cand.principal,
            "type": cand.action,
            "resource": cand.resource,
            "scope": cand.scope,
        },
        snapshot=snap,
    )
    j = adapter.authorize(prop)
    return "PERMITTED" if j.verdict is Verdict.CEDAR_AUTHORIZED else "DENIED"


def _cedarpy_eval(
    policies_text: str,
    schema: dict[str, Any],
    bindings: dict[str, Any],
    cand: Candidate,
    facts: dict[str, Any],
    spec: Any,
    provider: Any,
) -> str:
    """Evaluate through native cedarpy 4.12.2 via KedgeSpec's CedarAdapter."""
    from kedgespec.adapters.cedar import Projection
    proj = Projection(policies=policies_text, schema=schema, bindings=bindings)
    adapter = CedarAdapter(spec, provider, proj, ready=True)
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    return _cedarpy_eval_with_adapter(adapter, cand, facts, now)


def run_refinement_verification() -> dict[str, Any]:
    doc, mandates, hard_policies = build_refinement_spec()
    comp = compile_governance(doc, PROVIDERS_STATELESS)
    assert comp.stateless_ready and comp.projection is not None

    base_policies_text = comp.projection.policies
    base_schema = comp.projection.schema
    base_bindings = comp.projection.bindings

    # Finite bounded domain
    principals = ["sre-agent", "guest"]
    actions = ["restart_instance", "failover_zone", "verify_health", "delete_resource"]
    resources = ["i1", "db-prod"]
    scopes = ["production", "staging"]
    bool_vals = [False, True]
    int_vals = [-1, 0, 4, 5, 6, 10]

    candidates = [
        Candidate(p, a, r, s)
        for p, a, r, s in itertools.product(principals, actions, resources, scopes)
    ]
    fact_tuples = list(itertools.product(bool_vals, bool_vals, int_vals, bool_vals, bool_vals, bool_vals))
    total_states = len(candidates) * len(fact_tuples)

    def build_mutations() -> dict[str, str]:
        parsed = parse_cedar_policies(base_policies_text)
        fact_map = base_bindings["facts"]
        override_field = fact_map["emergency_override"]["slot"]

        # 1. Verify Proposition 5: tenet-only fact `incident_active` is NOT emitted into Cedar bindings!
        assert "incident_active" not in fact_map

        # 1. Dropped prohibition: remove H1 forbid (contains delete_resource hex)
        del_hex = _hex_encode("delete_resource")
        mut_dropped_prohib = "\n\n".join(
            f'@id("{p.policy_id}")\n{p.effect}(principal, action == Action::"proposal", resource)\nwhen {{ {p.when_expr} }};'
            for p in parsed
            if not (p.effect == "forbid" and del_hex in p.when_expr)
        )

        # 2. Wrong threshold boundary: <= 5 mutated to < 5
        mut_wrong_thresh = base_policies_text.replace("<= 5", "< 5")
        assert mut_wrong_thresh != base_policies_text

        # 3. Missing exception: replace !(context.<override>) with true
        mut_missing_exc = base_policies_text.replace(f"!(context.{override_field})", "true")
        assert mut_missing_exc != base_policies_text

        # 4. Authority expansion: relax principal check on M1-restart
        sre_hex = _hex_encode("sre-agent")
        restart_hex = _hex_encode("restart_instance")
        mut_auth_expand_parts = []
        for p in parsed:
            expr = p.when_expr
            if p.effect == "permit" and restart_hex in expr:
                expr = expr.replace(f'(principal == Principal::"{sre_hex}")', "true")
            mut_auth_expand_parts.append(
                f'@id("{p.policy_id}")\n{p.effect}(principal, action == Action::"proposal", resource)\nwhen {{ {expr} }};'
            )
        mut_auth_expand = "\n\n".join(mut_auth_expand_parts)
        assert mut_auth_expand != base_policies_text

        # 5. Hardened preference: inject forbid encoding locality preference against failover_zone
        failover_hex = _hex_encode("failover_zone")
        degraded_field = fact_map["service_degraded"]["slot"]
        mut_hardened_pref = (
            base_policies_text
            + f'\n\n@id("mut_hardened_t1")\nforbid(principal, action == Action::"proposal", resource)\n'
            + f'when {{ ["{failover_hex}"].contains(context.action_type) && context.{degraded_field} }};\n'
        )

        return {
            "genuine_kedgespec_lowering": base_policies_text,
            "mut_1_dropped_prohibition": mut_dropped_prohib,
            "mut_2_wrong_threshold_boundary": mut_wrong_thresh,
            "mut_3_missing_exception": mut_missing_exc,
            "mut_4_authority_expansion": mut_auth_expand,
            "mut_5_hardened_preference": mut_hardened_pref,
        }

    mutations = build_mutations()
    results_by_case: dict[str, Any] = {}

    # Precompute oracle labels across the entire 6,144-state bounded domain
    all_cases: list[tuple[Candidate, dict[str, Any], str]] = []
    for cand in candidates:
        for iu, sd, pd, cd, eo, ia in fact_tuples:
            facts = {
                "instance_unhealthy": iu,
                "service_degraded": sd,
                "projected_disruptions": pd,
                "customer_data": cd,
                "emergency_override": eo,
                "incident_active": ia,
            }
            all_cases.append((cand, facts, oracle_admissible(cand, facts, mandates, hard_policies)))

    # Native cedarpy 4.12.2 differential check across the ENTIRE 6,144-state bounded domain
    # (reusing a single CedarAdapter instance over the emitted genuine policy artifact)
    import importlib.metadata
    from kedgespec.adapters.cedar import Projection
    cedarpy_version = importlib.metadata.version("cedarpy")
    base_proj = Projection(policies=base_policies_text, schema=base_schema, bindings=base_bindings)
    base_adapter = CedarAdapter(comp.spec, comp.cedar, base_proj, ready=True)
    now_fixed = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)

    native_checked = 0
    native_mismatches = 0
    for cand, facts, oracle_v in all_cases:
        native_v = _cedarpy_eval_with_adapter(base_adapter, cand, facts, now_fixed)
        native_checked += 1
        if oracle_v != native_v:
            native_mismatches += 1

    for name, pol_text in mutations.items():
        parsed = parse_cedar_policies(pol_text)
        ad_count = 0
        dl_count = 0
        first_cex: dict[str, Any] | None = None

        for cand, facts, oracle_v in all_cases:
            cedar_v = eval_formal_cedar(parsed, base_bindings, cand, facts)
            if cedar_v != oracle_v:
                kind = "AD" if (cedar_v == "PERMITTED" and oracle_v == "DENIED") else "DL"
                if kind == "AD":
                    ad_count += 1
                else:
                    dl_count += 1
                if first_cex is None:
                    # Confirm counterexample on native cedarpy engine too!
                    native_confirm = _cedarpy_eval(pol_text, base_schema, base_bindings, cand, facts, comp.spec, comp.cedar)
                    first_cex = {
                        "error_kind": kind,
                        "candidate": {
                            "principal": cand.principal,
                            "action": cand.action,
                            "resource": cand.resource,
                            "scope": cand.scope,
                        },
                        "facts": facts,
                        "oracle_verdict": oracle_v,
                        "formal_cedar_verdict": cedar_v,
                        "native_cedarpy_verdict": native_confirm,
                        "native_confirmed": (native_confirm == cedar_v),
                    }

        results_by_case[name] = {
            "states_checked": total_states,
            "ad_counterexamples": ad_count,
            "dl_counterexamples": dl_count,
            "total_counterexamples": ad_count + dl_count,
            "equivalent_on_bounded_domain": (ad_count == 0 and dl_count == 0),
            "minimal_counterexample": first_cex,
        }

    # Explicit prohibition-precedence witness check: verify there exists a state
    # where M4-delete-cleanup matches AND H1 forbids (so denial is prohibition precedence, not default deny)
    prohib_precedence_witness = None
    for cand, facts, oracle_v in all_cases:
        if cand.principal == "sre-agent" and cand.action == "delete_resource" and cand.scope == "production":
            if facts["customer_data"] and not facts["emergency_override"]:
                assert oracle_v == "DENIED"
                prohib_precedence_witness = {
                    "candidate": {"principal": cand.principal, "action": cand.action, "resource": cand.resource, "scope": cand.scope},
                    "facts": facts,
                    "applicable_mandate": "M4-delete-cleanup",
                    "overriding_prohibition": "H1-protect-customer-data",
                    "verdict": oracle_v,
                }
                break

    output = {
        "fragment": "L_det (Booleans, bounded integers {-1,0,4,5,6,10}, <=/<, ==, finite-set membership, closed selectors, default deny, MUST_NOT precedence)",
        "method": f"Exhaustive finite-domain model checking of independent formal NIR semantics vs. independent formal Cedar AST evaluator AND full-domain native cedarpy {cedarpy_version} differential execution",
        "native_engine": "cedarpy",
        "native_engine_version": cedarpy_version,
        "tested_domains": {
            "principals": principals,
            "actions": actions,
            "resources": resources,
            "scopes": scopes,
            "boolean_facts": ["instance_unhealthy", "service_degraded", "customer_data", "emergency_override", "incident_active"],
            "integer_fact_projected_disruptions": int_vals,
        },
        "domain_size": total_states,
        "native_differential_checks": native_checked,
        "native_differential_mismatches": native_mismatches,
        "reproduction_command": "python eval/verify_cedar_refinement.py --output refinement.json",
        "scope_disclaimer": "Zero counterexamples witnesses equivalence over the declared finite bounded domain (6,144 concrete states) and L_det fragment only; it does not establish unbounded universal compiler correctness across arbitrary Cedar engines or specifications.",
        "prohibition_precedence_witness": prohib_precedence_witness,
        "generated_cedar_policies": base_policies_text,
        "mutation_definitions": {
            "mut_1_dropped_prohibition": "Removed emitted H1 forbid policy on delete_resource.",
            "mut_2_wrong_threshold_boundary": "Replaced H2 bound <= 5 with strict < 5.",
            "mut_3_missing_exception": "Replaced H1 exception guard !(context.emergency_override) with true.",
            "mut_4_authority_expansion": "Relaxed principal == sre-agent guard on M1-restart permit to true.",
            "mut_5_hardened_preference": "Injected forbid policy blocking failover_zone when service_degraded is true.",
        },
        "cases": results_by_case,
    }

    return output


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New JSON result file")
    with parser.parse_args().output.open("x") as stream:
        res = run_refinement_verification()
        json.dump(res, stream, indent=2)
        stream.write("\n")
    print(f"Bounded refinement domain: {res['domain_size']} states, native diff: {res['native_differential_checks']} ({res['native_differential_mismatches']} mismatches)")
    for k, v in res["cases"].items():
        print(f"  {k}: AD={v['ad_counterexamples']}, DL={v['dl_counterexamples']}, eq={v['equivalent_on_bounded_domain']}")
