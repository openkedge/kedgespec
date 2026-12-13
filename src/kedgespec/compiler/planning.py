"""Structural governance diffs and narrowly attributable authority witnesses."""

from itertools import product
from math import prod

from ..adapters.harness import RULE_GROUPS
from ..case import load_case
from ..evaluation import evaluate
from ..judgments import JudgmentType, Verdict, reference_profile
from ..nir import Governance
from .analysis import MandatoryRule, analyze_rule, walk
from .pipeline import Compilation, compile_governance


def _changes(before: dict, after: dict) -> dict:
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "modified": sorted(
            key for key in before.keys() & after.keys() if before[key] != after[key]
        ),
    }


def _rules(document: dict, group: str) -> dict:
    return {rule["id"]: rule for rule in document.get(group, [])}


def _requirements(document: dict) -> dict:
    return {
        (rule["id"], req["id"]): req
        for group in ("mandates", "hard_policies")
        for rule in document[group]
        for req in rule.get("requirements", ())
    }


def _authority_rules(document: dict, group: str) -> dict:
    return {
        identifier: {key: value for key, value in rule.items() if key != "requirements"}
        for identifier, rule in _rules(document, group).items()
    }


def _finite_witnesses(old, new) -> tuple[tuple[dict, ...], dict]:
    rules: tuple[MandatoryRule, ...] = (
        *old.mandates,
        *old.hard_policies,
        *new.mandates,
        *new.hard_policies,
    )
    facts = sorted({fact for rule in rules for fact in analyze_rule(rule).facts})
    expressions = [rule.when for rule in rules] + [
        rule.condition for rule in (*old.hard_policies, *new.hard_policies)
    ]
    if any(
        node.op not in {"literal", "fact", "and", "or", "not"} or node.kind != "boolean"
        for expr in expressions
        for node in walk(expr)
    ):
        return (), {
            "status": "UNDETERMINED",
            "scope": "mandatory Boolean guards and finite selector partitions",
            "cases": 0,
        }
    if any(
        any(fact in spec.facts and spec.facts[fact] != "boolean" for spec in (old, new))
        for fact in facts
    ):
        return (), {
            "status": "UNDETERMINED",
            "scope": "unsupported fact domain",
            "cases": 0,
        }
    fields = (
        ("principal", "principals"),
        ("type", "actions"),
        ("resource", "resources"),
        ("scope", "scopes"),
    )
    labels = []
    for _, prop in fields:
        names = {key for rule in rules for key in getattr(rule.selector, prop)} - {"*"}
        outside = "unlisted"
        while outside in names:
            outside += "-other"
        labels.append(sorted(names | {outside}))
    count = prod(map(len, labels)) * 3 ** len(facts)
    if count > 256:
        return (), {
            "status": "UNDETERMINED",
            "scope": "finite selector and three-valued Boolean domain",
            "cases": count,
            "limit": 256,
        }
    domain = []
    common = [name in old.facts and name in new.facts for name in facts]
    # An observation undeclared in one version has a different input contract.
    if not all(common):
        return (), {
            "status": "UNDETERMINED",
            "scope": "different mandatory fact declarations",
            "cases": 0,
        }
    for index, assignment in enumerate(
        product(*labels, product((None, False, True), repeat=len(facts)))
    ):
        *values, observed = assignment
        domain.append(
            {
                "version": "0.2",
                "action": dict(zip((name for name, _ in fields), values, strict=True)),
                "snapshot": {
                    "id": f"bounded-witness-{index}",
                    "at": "2000-01-01T00:00:00Z",
                    "observations": [
                        {"id": name, "fact": name, "value": value}
                        for name, value in zip(facts, observed, strict=True)
                        if value is not None
                    ],
                },
            }
        )
    return tuple(domain), {
        "status": "ENUMERATED",
        "scope": "finite selector partitions and three-valued Boolean facts",
        "cases": count,
    }


def _direction_class(changes: dict, direction: str) -> str:
    mandates = any(changes["mandates"].values())
    hard = any(changes["hard_policies"].values())
    if mandates and not hard:
        return "MANDATE_" + direction
    if hard and not mandates:
        return (
            "MANDATORY_STRENGTHENING"
            if direction == "CONTRACTION"
            else "MANDATORY_WEAKENING"
        )
    return "COMBINED_MANDATORY_CHANGE"


_MODALITIES = {
    "mandates": "MAY",
    "hard_policies": "MANDATORY",
    "tenets": "DISCRETIONARY",
    "obligations": "OBLIGATION",
    "budgets": "AGGREGATE_CONSTRAINT",
}
_REVALIDATION = {
    "mandates": ("snapshot_authorization", "snapshot_feasibility", "effect_admission"),
    "hard_policies": (
        "snapshot_authorization",
        "snapshot_feasibility",
        "effect_admission",
    ),
    "tenets": ("preference", "planning_rationale"),
    "obligations": ("future_obligation_applicability",),
    "budgets": ("reservation", "effect_admission"),
    "execution_requirements": ("execution_requirements", "effect_admission"),
    "facts": (
        "snapshot_authorization",
        "snapshot_feasibility",
        "preference",
        "effect_admission",
    ),
    "version": ("all_current_judgment_types",),
    "disclosure": ("judgment_disclosure",),
}


def _review(before, after, old_manifest, new_manifest, plan):
    """Summarize normalized structural changes and the existing witness evidence."""
    changes = plan["changes"]
    changed_artifacts = {
        name for names in changes["artifacts"].values() for name in names
    }
    affected: dict[str, set[str]] = {}
    for manifest in (old_manifest, new_manifest):
        for mapping in manifest.get("rule_mappings", ()):
            if mapping["artifact"] in changed_artifacts:
                affected.setdefault(mapping["rule"], set()).add(mapping["artifact"])

    rules = []
    for group, modality in _MODALITIES.items():
        old, new = _rules(before, group), _rules(after, group)
        for change, identifiers in changes.get(group, {}).items():
            for identifier in identifiers:
                lhs, rhs = old.get(identifier), new.get(identifier)
                rules.append(
                    {
                        "rule": identifier,
                        "group": group,
                        "change": change,
                        "before": lhs,
                        "after": rhs,
                        "modality_before": lhs.get("modality", modality)
                        if lhs is not None
                        else None,
                        "modality_after": rhs.get("modality", modality)
                        if rhs is not None
                        else None,
                        "affected_artifacts": sorted(affected.get(identifier, ())),
                    }
                )

    old_requirements, new_requirements = _requirements(before), _requirements(after)
    requirements = [
        {
            **item,
            "change": change,
            "before": old_requirements.get((item["rule"], item["requirement"])),
            "after": new_requirements.get((item["rule"], item["requirement"])),
        }
        for change, entries in changes["execution_requirements"].items()
        for item in entries
    ]
    metadata = {
        field: {"before": before.get(field), "after": after.get(field)}
        for field in sorted((before.keys() | after.keys()) - _MODALITIES.keys())
        if before.get(field) != after.get(field)
    }
    touched = {row["group"] for row in rules} | metadata.keys()
    if requirements:
        touched.add("execution_requirements")
    authority = plan["authority"]
    directions = {
        direction: sum(row["direction"] == direction for row in authority["witnesses"])
        for direction in ("EXPANSION", "CONTRACTION")
    }
    immediate_same = authority["relationship"] == "SAME_IMMEDIATE_AUTHORIZATION"
    return {
        "version": "0.1",
        "kind": "governance_change_review",
        "rules": rules,
        "declaration_changes": metadata,
        "execution_requirements": requirements,
        "affected_artifacts": changes["artifacts"],
        "authority": {
            "expansion": "WITNESSED"
            if directions["EXPANSION"]
            else "RULED_OUT_BY_STRUCTURAL_IDENTITY"
            if immediate_same
            else "UNKNOWN",
            "contraction": "WITNESSED"
            if directions["CONTRACTION"]
            else "RULED_OUT_BY_STRUCTURAL_IDENTITY"
            if immediate_same
            else "UNKNOWN",
            "witness_counts": directions,
            "review_required": bool(directions["EXPANSION"]) or not immediate_same,
            "scope": authority["scope"],
        },
        "preference_only": bool(rules) and touched <= {"tenets", "revision"},
        "may_require_revalidation": sorted(
            {kind for field in touched for kind in _REVALIDATION.get(field, ())}
        ),
        "unknowns": [
            "Provider deployment, live evidence and admissibility need separate verification.",
            *(
                []
                if immediate_same
                else [
                    "Witnesses establish individual changes. General implication remains undetermined."
                ]
            ),
        ],
        "coverage_gaps": plan["coverage"]["unresolved"],
        "approval": "REVIEW_EXACT_PLAN_BEFORE_DEPLOYMENT",
    }


def projection_changes(old: dict, new: dict) -> dict:
    """Compare the actual manifests even when a prior source is unavailable."""
    changes = {}

    def capabilities(manifest) -> dict:
        return {
            (item["rule"], item.get("requirement", ""), item["capability"]): item
            for item in manifest.get("assignments", ())
        }

    changes["capabilities"] = {
        name: [
            {"rule": rule, "requirement": req or None, "capability": cap}
            for rule, req, cap in entries
        ]
        for name, entries in _changes(capabilities(old), capabilities(new)).items()
    }
    changes["artifacts"] = _changes(
        {item["name"]: item["digest"] for item in old.get("artifacts", ())},
        {item["name"]: item["digest"] for item in new["artifacts"]},
    )

    return changes


def transition(
    before: dict,
    after: dict,
    providers: dict,
    *,
    witnesses: tuple[dict, ...] = (),
    finite: bool = False,
    execution: dict | None = None,
    unit: str | None = None,
    include_review: bool = False,
) -> dict:
    old, new = (
        compile_governance(before, providers, execution=execution, unit=unit),
        compile_governance(after, providers, execution=execution, unit=unit),
    )
    plan = compare(
        before,
        after,
        old.spec,
        old.manifest,
        new,
        witnesses=witnesses,
        finite=finite,
        include_review=include_review,
    )
    plan["coverage"]["basis"] = "SHARED_PROVIDER_CONFIGURATION"
    return plan


def compare(
    before: dict,
    after: dict,
    old_spec: Governance,
    old_manifest: dict,
    new: Compilation,
    *,
    witnesses: tuple[dict, ...],
    finite: bool,
    include_review: bool,
) -> dict:
    """Compare source semantics separately from historical provider coverage."""
    changes = {
        group: _changes(_rules(before, group), _rules(after, group))
        for group in RULE_GROUPS
    }
    if "budgets" in before or "budgets" in after:
        changes["budgets"] = _changes(
            _rules(before, "budgets"), _rules(after, "budgets")
        )
    changes["execution_requirements"] = {
        name: [
            {"rule": rule, "requirement": requirement} for rule, requirement in entries
        ]
        for name, entries in _changes(
            _requirements(before), _requirements(after)
        ).items()
    }

    changes.update(projection_changes(old_manifest, new.manifest))

    equivalent_inputs = before["facts"] == after["facts"] and all(
        _authority_rules(before, group) == _authority_rules(after, group)
        for group in ("mandates", "hard_policies")
    )
    authority_witnesses: list[dict] = []
    authority: dict = {
        "assurance": "FORMALLY_ESTABLISHED_IMPLICATION"
        if equivalent_inputs
        else "SEMANTIC_RELATIONSHIP_UNDETERMINED",
        "relationship": "SAME_IMMEDIATE_AUTHORIZATION"
        if equivalent_inputs
        else "UNDETERMINED",
        "scope": "Reference authorization at the supplied snapshot. Execution requirements and trace duties are separate.",
        "witnesses": authority_witnesses,
    }
    if finite:
        generated, coverage = _finite_witnesses(old_spec, new.spec)
        authority["finite_comparison"] = coverage
        witnesses = (*witnesses, *generated)
        authority["dimensions"] = {
            dimension: "STRUCTURALLY_EQUAL"
            if before.get(group, []) == after.get(group, [])
            else "CHANGED"
            for dimension, group in (
                ("delegated_authority", "mandates"),
                ("mandatory_constraints", "hard_policies"),
                ("preferences", "tenets"),
                ("obligations", "obligations"),
                ("aggregate", "budgets"),
            )
        }
        authority["dimensions"]["requirements"] = (
            "STRUCTURALLY_EQUAL"
            if _requirements(before) == _requirements(after)
            else "CHANGED"
        )
        authority["dimensions"]["justifications"] = (
            "STRUCTURALLY_EQUAL" if before == after else "UNDETERMINED"
        )
    for raw in witnesses:
        case = load_case(raw)
        if case.proposal is None:
            continue
        lhs, rhs = (
            next(
                item
                for item in evaluate(spec, case, profile=reference_profile("0.2"))
                if item.type is JudgmentType.AUTHORIZATION
            )
            for spec in (old_spec, new.spec)
        )
        decisions = (lhs.verdict, rhs.verdict)
        if decisions == (Verdict.NOT_AUTHORIZED, Verdict.AUTHORIZED):
            direction = "EXPANSION"
        elif decisions == (Verdict.AUTHORIZED, Verdict.NOT_AUTHORIZED):
            direction = "CONTRACTION"
        else:
            continue
        authority_witnesses.append(
            {
                "assurance": "COUNTEREXAMPLE_FOUND",
                "direction": direction,
                **(
                    {"classification": _direction_class(changes, direction)}
                    if finite
                    else {}
                ),
                **({"case": raw} if include_review else {}),
                "before": lhs.to_dict(),
                "after": rhs.to_dict(),
            }
        )
    plan = {
        "version": "0.2",
        "assurance": "STRUCTURAL_CHANGE",
        "before": old_manifest.get(
            "governance", {"revision": old_spec.revision, "digest": old_spec.digest}
        ),
        "after": new.manifest["governance"],
        "changes": changes,
        "authority": authority,
        "coverage": {
            "before": old_manifest.get("deployment_status"),
            "after": new.manifest["deployment_status"],
            "unresolved": new.manifest["unsupported"],
        },
    }
    if include_review:
        plan["review"] = _review(before, after, old_manifest, new.manifest, plan)
    return plan
