"""Machine-facing harness interface backed by the reference semantics."""

from __future__ import annotations

from copy import deepcopy
from itertools import combinations
from pathlib import Path

from ..adapters.harness import RULE_GROUPS
from ..case import Case, Proposal, Snapshot, utc_text
from ..evaluation import evaluate
from ..judgments import (
    Assurance,
    CrossPlaneJudgmentType,
    Grounds,
    Issuer,
    Judgment,
    JudgmentProfile,
    JudgmentType,
    ProposalSubject,
    TemporalScope,
    Verdict,
    derive,
    reference_profile,
)
from ..nir import Action, Governance, load_governance
from ..serialization import ValidationError, digest, read_document, validate_structure


class Harness:
    def __init__(self, bundle: dict):
        validate_structure("harness", bundle, "0.2")
        body = {key: value for key, value in bundle.items() if key != "artifact_digest"}
        if digest(body) != bundle["artifact_digest"]:
            raise ValidationError("harness bundle digest mismatch")
        if bundle["disclosure"]["agent_plane"] != "full" or not isinstance(
            bundle["nir"], dict
        ):
            raise ValidationError(
                "the source restricts loading a full agent governance bundle"
            )
        self._spec: Governance = load_governance(bundle["nir"])
        governance = bundle["governance"]
        if (
            self._spec.digest != governance["digest"]
            or self._spec.revision != governance["revision"]
            or self._spec.agent_disclosure != "full"
        ):
            raise ValidationError(
                "harness bundle governance identity or disclosure does not match its source"
            )
        self._source = deepcopy(bundle["nir"])
        self._rule_ids = tuple(
            rule["id"] for group in RULE_GROUPS for rule in self._source[group]
        )
        if tuple(bundle["rule_ids"]) != self._rule_ids:
            raise ValidationError(
                "harness bundle rule mapping does not match its source"
            )
        self._profile = reference_profile("0.2", plane="agent")
        self._agent = JudgmentProfile(
            "0.2",
            "agent",
            Issuer(bundle["provider"], "agent"),
            Assurance.AGENT_REPORTED,
        )

    @classmethod
    def from_file(cls, path: Path) -> Harness:
        return cls(read_document(path))

    def capabilities(self, context: Proposal | None = None) -> dict:
        result: dict = {
            "revision": self._spec.revision,
            "digest": self._spec.digest,
            "rule_ids": list(self._rule_ids),
        }
        if context is None:
            return result
        result["mandates"] = [
            rule.id
            for rule in self._spec.mandates
            if rule.selector.matches(context.action)
        ]
        result["hard_policies"] = [
            rule.id
            for rule in self._spec.hard_policies
            if rule.selector.matches(context.action)
        ]
        result["preflight"] = self.preflight(context.action, context.snapshot).to_dict()
        return result

    def guidance(self) -> dict:
        """Return the rule classes in a verified full-disclosure agent bundle."""
        return {
            "governance": self.capabilities(),
            "delegation": deepcopy(self._source["mandates"]),
            "mandatory_boundaries": deepcopy(self._source["hard_policies"]),
            "tenets": deepcopy(self._source["tenets"]),
            "follow_up": deepcopy(self._source["obligations"]),
        }

    def budgets(self, context: Proposal, *, observed: dict | None = None) -> list[dict]:
        """Expose declared budget limits and explicitly cache any prior provider observation."""
        observed = observed or {}
        cached = {row["budget"]: row for row in observed.get("budgets", [])}
        return [
            {
                **budget.to_dict(),
                "observed_as_of": observed.get("as_of"),
                "availability": cached.get(budget.id),
                "assurance": "NON_AUTHORITATIVE_SNAPSHOT",
            }
            for budget in self._spec.budgets.values()
            if budget.scope == context.action["scope"]
            and context.action["principal"] in budget.ceilings
        ]

    def assess(self, action: Action, snapshot: Snapshot) -> tuple[Judgment, ...]:
        return evaluate(
            self._spec,
            Case(Proposal(action, snapshot), version="0.2"),
            profile=self._profile,
        )

    def preflight(self, action: Action, snapshot: Snapshot) -> Judgment:
        return next(
            item
            for item in self.assess(action, snapshot)
            if item.type is JudgmentType.FEASIBILITY
        )

    def requirements(self, action: Action, snapshot: Snapshot) -> Judgment:
        return next(
            item
            for item in self.assess(action, snapshot)
            if item.type is JudgmentType.EXECUTION_REQUIREMENTS
        )

    def _pair(
        self, left: Action, right: Action, context: Snapshot | tuple[Snapshot, Snapshot]
    ) -> tuple[Judgment, ...]:
        lhs, rhs = context if isinstance(context, tuple) else (context, context)
        if lhs.id == rhs.id and lhs != rhs:
            raise ValidationError(
                "different comparison snapshots must have distinct IDs"
            )
        return evaluate(
            self._spec,
            Case(Proposal(left, lhs), Proposal(right, rhs), version="0.2"),
            profile=self._profile,
        )

    def compare(
        self, left: Action, right: Action, context: Snapshot | tuple[Snapshot, Snapshot]
    ) -> Judgment:
        return next(
            item
            for item in self._pair(left, right, context)
            if item.type is JudgmentType.PREFERENCE
        )

    def compare_candidates(self, candidates: dict[str, Proposal]) -> dict:
        """Report raw pairwise evidence and cycle members without selecting a winner."""
        edges: dict[str, set[str]] = {name: set() for name in candidates}
        pairs, judgments = [], {}
        for left, right in combinations(sorted(candidates), 2):
            a, b = candidates[left], candidates[right]
            for item in self._pair(a.action, b.action, (a.snapshot, b.snapshot)):
                judgments[item.id] = item
                if item.type is JudgmentType.PREFERENCE:
                    pairs.append(
                        {
                            "left": left,
                            "right": right,
                            "verdict": item.verdict,
                            "judgment": item.id,
                        }
                    )
                    if item.verdict is Verdict.LEFT_PREFERRED:
                        edges[left].add(right)
                    elif item.verdict is Verdict.RIGHT_PREFERRED:
                        edges[right].add(left)
        reachable = {name: set(targets) for name, targets in edges.items()}
        for middle in sorted(edges):
            for targets in reachable.values():
                if middle in targets:
                    targets.update(reachable[middle])
        return {
            "pairs": pairs,
            "cycle_members": sorted(
                name for name in reachable if name in reachable[name]
            ),
            "ordering_assurance": "RAW_PAIRWISE_SUPPORT",
            "judgments": [item.to_dict() for item in judgments.values()],
        }

    def explain(self, judgment: Judgment) -> dict:
        if judgment.governance.digest != self._spec.digest:
            raise ValidationError("judgment belongs to a different governance artifact")
        doc = judgment.to_dict()
        validate_structure("judgment", doc, judgment.version)
        referenced = set(judgment.rule_references)
        rules = [
            rule
            for group in RULE_GROUPS
            for rule in self._source[group]
            if rule["id"] in referenced
        ]
        return {"judgment": doc, "source_rules": deepcopy(rules)}

    def report_rationale(
        self, proposal: Proposal, rationale: str, dependencies: tuple[Judgment, ...]
    ) -> Judgment:
        if not rationale.strip():
            raise ValidationError("the public rationale must be nonempty")
        if any(item.governance.digest != self._spec.digest for item in dependencies):
            raise ValidationError(
                "rationale dependencies must share the governance artifact"
            )
        evidence = self.assess(proposal.action, proposal.snapshot)[0]
        grounds = Grounds(contexts=set(evidence.context_references))
        return derive(
            self._spec,
            CrossPlaneJudgmentType.AGENT_RATIONALE,
            ProposalSubject(
                kind="proposal", action=proposal.action, snapshot=proposal.snapshot.id
            ),
            Verdict.RATIONALE_REPORTED,
            grounds,
            rationale,
            TemporalScope("snapshot", utc_text(proposal.snapshot.at)),
            dependencies=tuple(item.id for item in dependencies),
            profile=self._agent,
        )
