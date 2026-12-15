"""Gateway installation management. Business operations are outside this interface."""

import json
from time import time_ns

from ..adapters.kedgeflow.composition import authority_publication
from ..serialization import ValidationError, digest
from . import external
from .approval import verify_approval
from .journal import Journal, heads, tip
from .plan import desired
from .workspace import Workspace

ACTIONS = {"ADOPT", "CREATE", "UPDATE", "MOVE", "HANDOFF"}


def gateway_inputs(work, providers, config, compiled, resolution):
    return {
        "providers": digest(providers),
        "execution": digest(config),
        "lock": resolution.lock["id"] if resolution.lock else None,
        "binding": work.config["binding"],
        "governance": compiled.manifest["governance"],
    }


def targets_match(work, providers):
    return {p["adapter"]: p["id"] for p in providers["providers"]} == work.config[
        "targets"
    ]


def query(send, reader, scope):
    snapshot = external.inspect(send)
    writer = reader(scope["tenant"], scope["resource"]["id"])
    return snapshot, writer


def evidence(observed, proposal, now):
    snapshot, writer = observed
    subplan = proposal["gateway"]
    status, detail = external.verify_observation(subplan, snapshot, now_ms=now)
    ack = snapshot["acknowledgement"]
    current = snapshot["installation"]
    target = (
        isinstance(writer, dict)
        and writer.get("request") == proposal["writer"]
        and writer.get("status") == "installed"
        and type(writer.get("target_time_ms")) is int
        and writer["target_time_ms"] > 0
    )
    return {
        "installed": current and current["digest"],
        "acknowledgement": ack and ack["digest"],
        "gateway": status,
        "diagnostic": detail["diagnostic"],
        "valid_until_ms": detail.get("valid_until_ms"),
        "writer": "EXACT" if target else "UNVERIFIED",
        "writer_evidence": digest(writer) if writer else None,
        "verified": target and status == "OBSERVED_ADOPTION",
    }


def _handoff(handoff, old, new):
    if (
        not isinstance(handoff, dict)
        or set(handoff) != {"from", "to", "holds", "receipts", "duties", "protections"}
        or handoff["from"] != old
        or handoff["to"] != new
        or any(
            handoff[k] != "retain"
            for k in ("holds", "receipts", "duties", "protections")
        )
    ):
        raise ValidationError(
            "handoff must retain protections, holds, receipts and duties with the named successor"
        )


class GatewayGroup:
    contract = "kedgespec/deployment-group/1"

    def __init__(
        self,
        work: Workspace,
        journal: Journal,
        send,
        reader,
        *,
        signed=None,
        move_from=None,
        handoff=None,
        clock=lambda: time_ns() // 1_000_000,
        approval=None,
    ):
        if "binding" not in work.config:
            raise ValidationError(
                "gateway requires a v0.5 workspace with an explicit binding"
            )
        if (
            work.config["approval"] != "ed25519_team"
            and journal.token() != "local_sqlite"
        ):
            raise ValidationError("shared backend requires signed team approval")
        self.work = work
        self.journal = journal
        self.send = send
        self.reader = reader
        self.signed = signed
        self.move_from = move_from
        self.handoff = handoff
        self.clock = clock
        self.approval = approval

    def observe(self):
        return query(self.send, self.reader, self.work.execution())

    def _context(self):
        if Workspace.load(self.work.root).identity != self.work.identity:
            raise ValidationError("workspace changed during deployment")
        _, providers, compiled, resolution = desired(self.work)
        config = self.work.execution()
        if not config.get("external_composition"):
            raise ValidationError("requires a reviewed M22 enrollment")
        binding = self.work.config["binding"]
        if binding["address"].split("/")[0] != self.work.config["environment"]:
            raise ValidationError("binding address must start with the environment")
        # Scope ownership by the native control slot, independently of aliases,
        # operator-selected endpoints, resource versions and policy revisions.
        key = digest(
            {
                "tenant": config["tenant"],
                "domain": config["conflict_domain"],
                "component": binding["component"],
            }
        )
        history = self.journal.history()
        current = heads(history)
        previous = current.get(key)
        if previous and previous["workspace"] != self.work.id:
            raise ValidationError("another workspace owns this installation")
        for other in current.values():
            if other["identity"] != key and (
                other["address"] == binding["address"]
                or other["workspace"] == self.work.id
            ):
                raise ValidationError(
                    "address or workspace already owns another installation"
                )
        inputs = gateway_inputs(self.work, providers, config, compiled, resolution)
        return (
            history,
            previous,
            compiled,
            config,
            {
                "version": "1",
                "kind": "binding_plan",
                "contract": self.contract,
                "workspace": self.work.identity,
                "identity": key,
                "inputs": inputs,
                "compilation": digest(compiled.manifest),
                "journal": tip(history),
                "backend": self.journal.token(),
                "generation": previous["generation"] if previous else 0,
                "owner": self.work.config["owner"],
                "address": binding["address"],
                "declared": {
                    "unit": self.work.config["unit"],
                    "owner": self.work.config["owner"],
                    "revision": compiled.spec.revision,
                    "digest": compiled.spec.digest,
                    "semantic_profile": compiled.spec.version,
                },
            },
        )

    def propose(self):
        return self._proposal()[0]

    def _proposal(self):
        _, previous, compiled, config, body = self._context()

        def result(action, reason=None, native=None):
            record = {**body, "disposition": action, "reason": reason}
            return {"id": digest(record), **record}, native

        if previous and previous["pending"]:
            return result(
                "RECOVERY_REQUIRED", "query the original operation with binding recover"
            )
        if not compiled.external_compatible:
            return result("BLOCKED", compiled.manifest["unsupported"])
        binding = self.work.config["binding"]
        if not targets_match(self.work, self.work.providers()):
            return result("BLOCKED", "projection target inventory differs")
        target = authority_publication(compiled, binding["publication"])
        body["writer"] = target
        snapshot, writer = query(self.send, self.reader, config)
        current = snapshot["installation"]
        prior = current and current["digest"]
        body["prior_installation"] = prior
        body["observed_head"] = (
            external._install_head(snapshot["installation_payload"])
            if current
            else None
        )
        if previous and previous["verified"]["installed"] != prior:
            return result(
                "BLOCKED", "native installation changed outside the reviewed lineage"
            )
        if previous and previous["writer"]["resource"] != target["resource"]:
            return result(
                "BLOCKED", "resource replacement requires a fenced retirement"
            )
        if (
            current
            and snapshot["installation_payload"]["registration"]["acknowledger"][
                "component_id"
            ]
            != binding["component"]
        ):
            return result("BLOCKED", "gateway identity mismatch")
        same = (
            previous
            and previous["compilation"] == body["compilation"]
            and previous["inputs"]["execution"] == body["inputs"]["execution"]
        )
        if (
            previous
            and previous["inputs"]["binding"]["component"] != binding["component"]
        ):
            return result(
                "BLOCKED", "component replacement requires a fenced retirement"
            )
        body["protections"] = {
            "lost": "REVIEW_POLICY_DELTA" if not same else [],
            "retirement": "UNSUPPORTED",
            "writer_first": True,
            "runtime_liabilities": "RETAIN_AT_ORIGINAL_WRITER",
            "visibility": "UNCHANGED",
        }
        action = (
            "NO_CHANGES"
            if same
            else "UPDATE"
            if previous
            else "ADOPT"
            if current
            else "CREATE"
        )
        if previous:
            moved = previous["address"] != body["address"]
            changed = previous["owner"] != body["owner"]
            if moved or changed:
                if not same or (moved and changed):
                    return result(
                        "BLOCKED", "separate ownership, address and policy changes"
                    )
                if moved:
                    if self.move_from != previous["address"]:
                        return result("BLOCKED", "explicit --move-from required")
                    body["move_from"] = previous["address"]
                    action = "MOVE"
                else:
                    _handoff(self.handoff, previous["owner"], body["owner"])
                    body["handoff"] = self.handoff
                    action = "HANDOFF"
            if same and {
                k: v for k, v in previous["inputs"].items() if k != "binding"
            } != {k: v for k, v in body["inputs"].items() if k != "binding"}:
                return result(
                    "BLOCKED", "changed input pins require a new signed revision"
                )
            if (
                same
                and previous["inputs"]["binding"]["publication"]
                != binding["publication"]
            ):
                return result("BLOCKED", "writer publication differs")
        native = None
        if same:
            body["gateway"] = previous["gateway"]
        else:
            if not self.signed:
                return result(
                    "BLOCKED", "supply the three signed native records for exact review"
                )
            try:
                native = external.prepare(
                    compiled, snapshot, self.signed, existing=action == "ADOPT"
                )
            except ValidationError:
                return result(
                    "BLOCKED",
                    "signed records differ from desired registration, authority or predecessor",
                )
            registration = json.loads(self.signed["install"])["payload"]["registration"]
            component = registration["acknowledger"]
            if (
                component["component_id"] != binding["component"]
                or component["workload_id"]
                != config["external_composition"]["gateway_workload"]
            ):
                return result("BLOCKED", "native component differs from enrollment")
            body["gateway"] = {
                k: native[k]
                for k in (
                    "id",
                    "expected_installation",
                    "installation_digest",
                    "enforcement",
                )
            }
        body["observed"] = evidence((snapshot, writer), body, self.clock())
        if body["observed"]["writer"] != "EXACT":
            return result(
                "BLOCKED",
                "verify the new writer authority and fence outstanding grants first",
            )
        if action not in ("UPDATE", "CREATE") and not body["observed"]["verified"]:
            return result("BLOCKED", "a current gateway acknowledgement is required")
        return result(action, native=native)

    def prepare(self, proposal):
        fresh, native = self._proposal()
        if proposal != fresh:
            raise ValidationError(
                "STALE_PLAN: binding inputs, writer or gateway changed"
            )
        return native

    def activate(self, proposal):
        native = self.prepare(proposal)
        action = proposal["disposition"]
        if action == "NO_CHANGES":
            return {"status": "NO_CHANGES", "generation": proposal["generation"]}
        if action not in ACTIONS:
            raise ValidationError("blocked binding plan")
        if not self.approval:
            raise ValidationError("exact binding approval required")
        if self.work.config["approval"] == "ed25519_team":
            approval = verify_approval(self.approval, self.work, proposal)
            if approval["detail"]["mechanism"] != "ed25519_team":
                raise ValidationError("signed approval required")
        else:
            approval = self.approval(self.work, proposal)
        if approval["plan"] != proposal["id"]:
            raise ValidationError("approval differs from the reviewed plan")
        state = {
            k: proposal[k]
            for k in (
                "address",
                "identity",
                "inputs",
                "owner",
                "gateway",
                "compilation",
                "generation",
                "writer",
            )
        }
        prior = heads(self.journal.history()).get(proposal["identity"])
        state.update(
            workspace=self.work.id,
            pending=proposal["id"],
            approval=approval,
            release=proposal,
            verified=prior["verified"] if prior else None,
        )
        intent = self.journal.append(proposal["journal"], "INTENT", state)
        if action in ("CREATE", "UPDATE"):
            try:
                # The server's revision CAS is the native fence. Never retry a lost reply.
                for kind in ("publish_policy", "register_descriptor", "install"):
                    if kind == "install":
                        latest = query(self.send, self.reader, proposal["writer"])
                        if (latest[0]["installation"] or {}).get("digest") != proposal[
                            "prior_installation"
                        ] or evidence(latest, proposal, self.clock())[
                            "writer"
                        ] != "EXACT":
                            raise ValidationError(
                                "provider fence changed before install"
                            )
                    if (
                        self.journal.token() != proposal["backend"]
                        or tip(self.journal.history()) != intent["id"]
                    ):
                        raise ValidationError("deployment writer fenced")
                    if self.work.config["approval"] == "ed25519_team":
                        verify_approval(
                            self.approval, self.work, proposal, receipt=approval["id"]
                        )
                    external.Adoption._apply(self.send, kind, native["signed"][kind])
            except (OSError, ValidationError):
                return {"status": "RECOVERY_REQUIRED", "operation": proposal["id"]}
        return self._finish(intent["id"], state)

    def _finish(self, head, state):
        proof = self._read(state)
        if not proof["verified"]:
            partial = {**state, "last_observation": proof}
            self.journal.append(head, "PARTIAL", partial)
            return {
                "status": "RECOVERY_REQUIRED",
                "operation": state["pending"],
                "observation": proof,
            }
        final = {
            **state,
            "pending": None,
            "generation": state["generation"] + 1,
            "verified": proof,
            "last_observation": proof,
        }
        self.journal.append(head, "VERIFIED", final)
        return {
            "status": "DEPLOYED",
            "generation": final["generation"],
            "observation": proof,
        }

    def _read(self, state):
        try:
            return evidence(
                query(self.send, self.reader, state["writer"]), state, self.clock()
            )
        except (OSError, ValidationError):
            return {"verified": False, "diagnostic": "UNVERIFIED_OBSERVATION"}

    def _stored(self):
        history = self.journal.history()
        rows = [
            row for row in heads(history).values() if row["workspace"] == self.work.id
        ]
        if len(rows) != 1:
            raise ValidationError("no managed binding for this workspace")
        return tip(history), rows[0]

    def recover(self):
        head, state = self._stored()
        if not state["pending"]:
            return {"status": "NO_RECOVERY_NEEDED"}
        if (
            state["release"]["backend"] != "local_sqlite"
            or state["approval"].get("detail", {}).get("mechanism") == "ed25519_team"
        ):
            if getattr(self.approval, "mechanism", None) != "ed25519_team":
                raise ValidationError("recovery identity required")
            auth = self.approval.authorize(
                state["release"]["workspace"]["environment"],
                state["pending"],
                ("recovery",),
                independent_of=state["approval"]["detail"],
            )
            state = {**state, "recovery": auth}
        return self._finish(head, state)

    def verify(self):
        _, state = self._stored()
        observation = self._read(state)
        return {
            "status": "RECOVERY_REQUIRED"
            if state["pending"]
            else "IN_SYNC"
            if observation["verified"]
            else "DRIFT",
            "address": state["address"],
            "generation": state["generation"],
            "observed": observation,
        }
