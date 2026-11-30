"""Structural governance diffs and narrowly attributable authority witnesses."""

from ..adapters.harness import RULE_GROUPS
from ..case import load_case
from ..evaluation import evaluate
from ..judgments import JudgmentType, Verdict, reference_profile
from .pipeline import compile_governance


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


def transition(
    before: dict, after: dict, providers: dict, *, witnesses: tuple[dict, ...] = ()
) -> dict:
    old, new = (
        compile_governance(before, providers),
        compile_governance(after, providers),
    )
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

    def capabilities(result) -> dict:
        return {
            (item["rule"], item.get("requirement", ""), item["capability"]): item
            for item in result.manifest["assignments"]
        }

    changes["capabilities"] = {
        name: [
            {"rule": rule, "requirement": req or None, "capability": cap}
            for rule, req, cap in entries
        ]
        for name, entries in _changes(capabilities(old), capabilities(new)).items()
    }
    changes["artifacts"] = _changes(
        {item["name"]: item["digest"] for item in old.manifest["artifacts"]},
        {item["name"]: item["digest"] for item in new.manifest["artifacts"]},
    )

    equivalent_inputs = before["facts"] == after["facts"] and all(
        _authority_rules(before, group) == _authority_rules(after, group)
        for group in ("mandates", "hard_policies")
    )
    authority_witnesses: list[dict] = []
    authority = {
        "assurance": "FORMALLY_ESTABLISHED_IMPLICATION"
        if equivalent_inputs
        else "SEMANTIC_RELATIONSHIP_UNDETERMINED",
        "relationship": "SAME_IMMEDIATE_AUTHORIZATION"
        if equivalent_inputs
        else "UNDETERMINED",
        "scope": "Reference authorization at the supplied snapshot. Execution requirements and trace duties are separate.",
        "witnesses": authority_witnesses,
    }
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
            for spec in (old.spec, new.spec)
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
                "before": lhs.to_dict(),
                "after": rhs.to_dict(),
            }
        )
    return {
        "version": "0.2",
        "assurance": "STRUCTURAL_CHANGE",
        "before": old.manifest["governance"],
        "after": new.manifest["governance"],
        "changes": changes,
        "authority": authority,
        "coverage": {
            "before": old.manifest["deployment_status"],
            "after": new.manifest["deployment_status"],
            "unresolved": new.manifest["unsupported"],
        },
    }
