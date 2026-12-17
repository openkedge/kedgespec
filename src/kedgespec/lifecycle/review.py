"""Compare independently resolved review inputs without consulting deployment state."""

import sqlite3
from contextlib import closing
from pathlib import Path

from ..compiler.planning import compare
from ..serialization import ValidationError, digest, read_document
from .workspace import Workspace, write_json


def locations(resolution):
    return {
        rule: {key: row[key] for key in ("path", "line", "column")}
        for rule, row in resolution.mapping.items()
    }


def annotate(review, prior, current):
    for row in review["rules"]:
        rule = row["rule"]
        row["location"] = {"before": prior.get(rule), "after": current.get(rule)}


def pending_duties(workspace):
    path = workspace.path("state_dir") / "restart.sqlite"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='duty'"
        ).fetchone():
            return []
        return [
            {
                "rule": rule,
                "state": state,
                "count": count,
                "earliest_deadline": deadline,
            }
            for rule, state, count, deadline in db.execute(
                "SELECT json_extract(definition,'$.rule'),state,count(*),min(deadline) "
                "FROM duty WHERE state IN ('PENDING','DISPUTED') GROUP BY 1,2 ORDER BY 1,2"
            )
        ]


def fingerprint(workspace, providers, compiled, resolution):
    return {
        "workspace": workspace.identity["config_digest"],
        "providers": digest(providers),
        "execution": digest(
            compiled.manifest.get("execution", {}).get("configuration")
        ),
        "lock": resolution.lock["id"] if resolution.lock else None,
        "compilation": digest(compiled.manifest),
    }


def deployed_fingerprint(deployment, verification):
    """Bind the prior manifest to its recorded deployment inputs, never today's files."""
    inputs = verification.get("inputs")
    if (
        not deployment
        or not isinstance(inputs, dict)
        or not {"workspace", "providers", "dependency_lock"} <= inputs.keys()
    ):
        return None
    manifest = deployment["manifest"]
    compilation = digest(manifest)
    if compilation != deployment["pointer"]["compilation"]:
        raise ValidationError("deployed compilation differs from its recorded pointer")
    return {
        "workspace": inputs["workspace"],
        "providers": inputs["providers"],
        "execution": digest(manifest.get("execution", {}).get("configuration")),
        "lock": inputs["dependency_lock"],
        "compilation": compilation,
    }


def binding_fingerprint(plan):
    return {
        "workspace": plan["workspace"]["config_digest"],
        **{key: plan["inputs"][key] for key in ("providers", "execution", "lock")},
        "compilation": plan["compilation"],
    }


def plan_fingerprint(plan):
    if isinstance(plan, dict) and plan.get("kind") == "binding_plan":
        from .binding_review import verify_saved

        verify_saved(plan)
        return binding_fingerprint(plan)
    from .plan import verify_plan

    verify_plan(plan)
    return {
        "workspace": plan["workspace"]["config_digest"],
        "providers": plan["provider_config_digest"],
        "execution": digest(plan["manifest"].get("execution", {}).get("configuration")),
        "lock": plan["changes"].get("dependency_lock"),
        "compilation": plan["compilation"],
    }


def workspace_review(base, proposed, witnesses=()):
    from .plan import compatibility, desired

    old, new = Workspace.load(base), Workspace.load(proposed)
    if old.config["unit"] != new.config["unit"]:
        raise ValidationError("review requires the same governance unit")
    before, left, previous, old_source = desired(old)
    after, right, current, new_source = desired(new)
    report = compare(
        before,
        after,
        previous.spec,
        previous.manifest,
        current,
        witnesses=witnesses,
        finite=True,
        include_review=True,
    )
    annotate(report["review"], locations(old_source), locations(new_source))
    # A PR checkout never reads a runtime database or simulates live liabilities.
    if "binding" in new.config:
        from .bindings import targets_match

        gaps = list(current.manifest["unsupported"])
        if not targets_match(new, right):
            gaps.append(
                {
                    "rule": "$workspace",
                    "code": "TARGET_MISMATCH",
                    "detail": "Gateway projection target inventory differs.",
                }
            )
        if not current.external_compatible and not gaps:
            gaps.append(
                {
                    "rule": "$workspace",
                    "code": "UNSUPPORTED_GATEWAY",
                    "detail": "An enrolled external projection is required.",
                }
            )
    else:
        gaps = compatibility(new, current, [])
    report["coverage"]["unresolved"] = gaps
    report["review"]["coverage_gaps"] = gaps
    report["coverage"]["basis"] = "INDEPENDENT_WORKSPACE_INPUTS"
    report["review"]["approval"] = "SPECULATIVE_ONLY"
    inputs = {
        "base": fingerprint(old, left, previous, old_source),
        "proposed": fingerprint(new, right, current, new_source),
    }
    changed = [
        key for key in inputs["base"] if inputs["base"][key] != inputs["proposed"][key]
    ]
    authority = report["review"]["authority"]
    summary = {
        "version": "0.1",
        "kind": "speculative_review",
        "inputs": inputs,
        "changed": changed,
        "authority": {k: authority[k] for k in ("expansion", "contraction")},
        "comparison": report["authority"]["finite_comparison"],
        "gaps": len(report["coverage"]["unresolved"]),
        "report_digest": digest(report),
    }
    return {"id": digest(summary), **summary}, report


def _directions(authority):
    if authority is None:
        return None
    if not isinstance(authority, dict):
        raise ValidationError("invalid review authority")
    values = {key: authority.get(key) for key in ("expansion", "contraction")}
    if any(
        v not in ("RULED_OUT_BY_STRUCTURAL_IDENTITY", "UNKNOWN", "WITNESSED")
        for v in values.values()
    ):
        raise ValidationError("invalid review authority directions")
    return values


def _compare_base(expected, plan):
    if plan["kind"] == "binding_plan":
        generation = plan["generation"]
        baseline = plan.get("baseline_inputs")
    else:
        generation = plan["expected_generation"]
        review = plan["changes"].get("review", {})
        baseline = review.get("baseline_inputs")
        if review.get("status") == "BASELINE_SOURCE_UNAVAILABLE":
            baseline = None
    if generation == 0:
        return {"status": "NO_DEPLOYMENT", "changed": []}
    if not isinstance(baseline, dict) or set(baseline) != set(expected):
        return {"status": "UNAVAILABLE", "changed": []}
    changed = sorted(key for key in baseline if baseline[key] != expected[key])
    return {"status": "DIFFERENT" if changed else "MATCH", "changed": changed}


def compare_review(summary, plan):
    if (
        not isinstance(summary, dict)
        or summary.get("kind") != "speculative_review"
        or not isinstance(summary.get("inputs"), dict)
        or summary.get("id") != digest({k: v for k, v in summary.items() if k != "id"})
    ):
        raise ValidationError("review summary identity mismatch")
    expected = summary.get("inputs", {}).get("proposed")
    base = summary["inputs"].get("base")
    actual = plan_fingerprint(plan)
    if not isinstance(expected, dict) or set(expected) != set(actual):
        raise ValidationError("review is missing proposed input fingerprints")
    if not isinstance(base, dict) or set(base) != set(actual):
        raise ValidationError("review is missing base input fingerprints")
    planned = None
    if plan["kind"] == "governance_plan":
        planned = plan["changes"].get("review", {}).get("authority")
    return {
        "review": summary["id"],
        "changed": [key for key in actual if actual[key] != expected[key]],
        "baseline": _compare_base(base, plan),
        "authority": {
            "reviewed": _directions(summary.get("authority")),
            "planned": _directions(planned),
        },
        "plan": plan["id"],
        "disposition": plan["disposition"],
    }


def arguments(commands):
    command = commands.add_parser(
        "review",
        help="compare independently pinned workspaces, or check a deployment plan against review",
    )
    command.add_argument("--base", type=Path)
    command.add_argument("--workspace", type=Path)
    command.add_argument("--witness", type=Path, action="append", default=[])
    command.add_argument("--out", type=Path, help="save full sensitive report")
    command.add_argument("--against", type=Path, help="redacted review summary")
    command.add_argument("--plan", type=Path)
    command.add_argument(
        "--check-deployed-base",
        action="store_true",
        help="stop changes if the existing deployment differs from the reviewed base or cannot be compared",
    )


def run(args):
    if args.against or args.plan or args.check_deployed_base:
        if (
            not (args.against and args.plan)
            or args.base
            or args.workspace
            or args.out
            or args.witness
        ):
            raise ValidationError("use --against SUMMARY --plan PLAN alone")
        plan = read_document(args.plan)
        report = compare_review(read_document(args.against), plan)
        blocked = report["disposition"] in ("BLOCKED", "RECOVERY_REQUIRED")
        if (
            args.check_deployed_base
            and report["disposition"] != "NO_CHANGES"
            and report["baseline"]["status"] in ("DIFFERENT", "UNAVAILABLE")
        ):
            blocked = True
        return report, 3 if report["changed"] or blocked else 0
    if not (args.base and args.workspace):
        raise ValidationError("provide --base and --workspace directories")
    summary, report = workspace_review(
        args.base, args.workspace, tuple(read_document(p) for p in args.witness)
    )
    if args.out:
        write_json(args.out, report)
    return summary, 3 if summary["gaps"] else 0
