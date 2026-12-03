"""Portable action, native ABI and independently observed adoption conformance."""

import json
import runpy
import unittest
from base64 import b64encode
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time_ns

from cedarpy import Decision, Schema, is_authorized

from kedgespec.adapters.kedgeflow import canonical, proposal_digest, wire_digest
from kedgespec.adapters.kedgeflow.composition import EffectJournal
from kedgespec.adapters.kedgeflow.reservation import (
    DISTRIBUTED_COMMIT,
    POLICY,
    REGISTRATION,
    stage_proposal,
)
from kedgespec.compiler.pipeline import compile_governance, read_compilation
from kedgespec.execution.portable import BINDING, COMPOSITION, DESCRIPTOR
from kedgespec.execution.portable_operations import operation, validate_operation
from kedgespec.execution.profiles import RESTART_PROFILE, identity, pinned_schema
from kedgespec.lifecycle.external import (
    ACK_COVERAGE,
    PROFILE,
    Adoption,
    inspect,
    observe_deployment,
    prepare,
)
from kedgespec.reasoning.external import _registered_evidence
from kedgespec.serialization import ValidationError, read_document

ROOT = (
    Path(__file__).resolve().parents[2] / "examples" / "external-protected-reservation"
)
FIXTURES = Path(__file__).parent / "fixtures" / "kedgeflow"
FIXTURE_CONFIG = runpy.run_path(str(ROOT / "demo.py"))["fixture_config"]


def record(kind, payload):
    value = {
        "profile": PROFILE,
        "kind": kind,
        "key_id": "synthetic-fixture",
        "payload": payload,
        "signature": "A" * 86,
    }
    return {
        "record": canonical(value).decode(),
        "digest": wire_digest("enforcement-record", value),
    }


class PortableExecution(unittest.TestCase):
    def setUp(self):
        self.source = read_document(ROOT / "governance.yaml")
        self.providers = read_document(ROOT / "providers.yaml")
        self.config = FIXTURE_CONFIG()
        self.resource = self.config["resource"]
        self.compiled = self.compile()
        self.parameters = {
            "resource_id": self.resource["id"],
            "expected_version": 241,
            "reservation": "booking:pilot",
        }

    def compile(self, source=None, config=None):
        return compile_governance(
            source or self.source,
            self.providers,
            execution=config or self.config,
            unit="reservation",
        )

    def authorize(self, compiled, patch=None, *, entity=None):
        native = json.loads(compiled.artifacts[REGISTRATION])
        inputs = native["scope"]
        principal_id = wire_digest(
            "cedar-subject",
            {
                "tenant": inputs["tenant"],
                "subject": inputs["subject"],
            },
        )
        resource_id = wire_digest(
            "cedar-resource",
            {
                "tenant": inputs["tenant"],
                "resource": inputs["resource"],
            },
        )
        context = {
            "tenant": inputs["tenant"],
            "subject_issuer": inputs["subject"]["iss"],
            "subject_id": inputs["subject"]["sub"],
            "workload_id": inputs["workload"],
            "qid": "test-proposal",
            "action_id": inputs["action"]["id"],
            "action_version": inputs["action"]["version"],
            "descriptor_digest": inputs["action"]["digest"],
            "parameters_digest": "a" * 64,
            "resource_id": inputs["resource"]["id"],
            "resource_incarnation": inputs["resource"]["incarnation"],
            "audience": inputs["audience"],
            "conflict_domain": inputs["conflict_domain"],
            "delegation_digest": "b" * 64,
            "policy_epoch": native["policy"]["epoch"],
            "ownership_epoch": inputs["ownership_epoch"],
            "now_ms": 1791043200000,
            "obligation_ids": ["capacity"],
            "proposal_digest": "c" * 64,
            "evidence_manifest_digest": "d" * 64,
            "obligation_manifest_digest": native["policy_definition"][
                "obligation_manifest_digest"
            ],
        }
        decision = is_authorized(
            {
                "principal": f'KedgeFlow::Subject::"{entity or principal_id}"',
                "action": 'KedgeFlow::Action::"admit"',
                "resource": f'KedgeFlow::Resource::"{resource_id}"',
                "context": {**context, **(patch or {})},
            },
            compiled.artifacts[POLICY].decode(),
            [],
            schema=Schema.from_json_str(json.dumps(pinned_schema("cedar-leaf"))),
        )
        return decision.decision

    def distributed_source(self):
        source = deepcopy(self.source)
        source["obligations"] = [
            {
                "id": "review-commit",
                "trigger": source["mandates"][0]["selector"],
                "outcome": "reviewed",
                "deadline_seconds": 10,
                "responsible": {"event_principal": True},
                "violation_disposition": "operator_review",
            }
        ]
        return source

    def distributed_config(self):
        return {
            **self.config,
            "revocation": "at_target_commit",
            "target_audience": "https://sql.test/dispatch",
        }

    def test_distributed_policy_binds_exact_duty_semantics(self):
        source, config = self.distributed_source(), self.distributed_config()
        compiled = self.compile(source, config)
        self.assertTrue(compiled.external_compatible)
        self.assertEqual(self.authorize(compiled), Decision.Allow)
        binding = json.loads(compiled.artifacts[BINDING])
        self.assertEqual(binding["upstream_commit"], DISTRIBUTED_COMMIT)
        self.assertEqual(binding["revocation"], "acknowledged_target_commit")
        self.assertNotIn(COMPOSITION, self.compiled.artifacts)
        changed = deepcopy(source)
        changed["obligations"][0]["deadline_seconds"] = 11
        other = self.compile(changed, config)
        self.assertNotEqual(compiled.artifacts[POLICY], other.artifacts[POLICY])
        self.assertNotEqual(
            json.loads(compiled.artifacts[REGISTRATION])["policy"],
            json.loads(other.artifacts[REGISTRATION])["policy"],
        )
        with TemporaryDirectory() as directory:
            compiled.write(Path(directory))
            self.assertEqual(
                read_compilation(Path(directory)).artifacts[COMPOSITION],
                compiled.artifacts[COMPOSITION],
            )

    def test_distributed_compiler_refuses_unsupported_authority_and_evidence(self):
        config = self.distributed_config()
        source = self.distributed_source()
        source["mandates"][0]["requirements"].extend(
            [
                {
                    "id": "operator-signoff",
                    "kind": "approval",
                    "payload": {
                        "approval_type": "reserve",
                        "authority": "reservation-owner",
                        "binding": "exact_action",
                    },
                },
                {
                    "id": "independent-check",
                    "kind": "fresh_evidence",
                    "payload": {
                        "fact": "capacity_available",
                        "subject": "action_resource",
                        "max_age_seconds": 5,
                        "source_profile": "unregistered-sensor",
                    },
                },
            ]
        )
        result = self.compile(source, config)
        self.assertFalse(result.external_compatible)
        self.assertNotIn(POLICY, result.artifacts)
        self.assertEqual(
            sum(
                gap["code"] == "EXECUTION_REQUIREMENT_UNSUPPORTED"
                for gap in result.manifest["unsupported"]
            ),
            2,
        )
        mismatched = self.compile(
            self.distributed_source(),
            {**config, "revocation": "before_protected_dispatch"},
        )
        self.assertFalse(mismatched.external_compatible)

    def test_external_liability_survives_restart_and_blocks_reissue(self):
        compiled = self.compile(self.distributed_source(), self.distributed_config())
        proposed = operation(
            compiled, id="original", expected_version=241, parameters=self.parameters
        )
        replacement = operation(
            compiled, id="retry", expected_version=241, parameters=self.parameters
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "journal.sqlite"
            EffectJournal(path).retain(compiled, proposed, "1" * 64, "2" * 64)
            reopened = EffectJournal(path)
            self.assertEqual(
                reopened.status(proposed["digest"])["state"],
                "UNKNOWN_LIABILITY_RETAINED",
            )
            self.assertEqual(reopened.duties(proposed["digest"]), [])
            reopened.retain(compiled, proposed, "1" * 64, "2" * 64)
            with self.assertRaisesRegex(ValidationError, "already bound"):
                reopened.retain(compiled, replacement, "3" * 64, "4" * 64)

    def test_profiles_separate_local_adoption_and_native_policy(self):
        compiled = self.compiled
        self.assertTrue(compiled.external_compatible)
        self.assertFalse(compiled.ready)
        self.assertEqual(compiled.manifest["execution"]["qualification"], "UNQUALIFIED")
        self.assertEqual(compiled.manifest["assurance"]["deployment"], "UNDEPLOYED")
        descriptor = json.loads(compiled.artifacts[DESCRIPTOR])
        self.assertEqual(
            wire_digest("parameter-schema", descriptor["parameter_schema"]),
            "e7ee9093ad716ccda9e6bd97d3b1006107a8df517d94e617c80a965d7bab2683",
        )
        self.assertEqual(
            descriptor["parameter_schema"],
            pinned_schema("postgres-reservation")["$defs"]["Parameters"],
        )
        self.assertEqual(
            RESTART_PROFILE.descriptor()["parameter_schema"]["required"], ["mode"]
        )
        self.assertEqual(self.authorize(compiled), Decision.Allow)
        self.assertEqual(
            self.authorize(compiled, entity="wrong-native-subject"), Decision.Deny
        )
        for key, val in {
            "audience": "https://other.example.test",
            "policy_epoch": 8,
            "ownership_epoch": 6,
            "descriptor_digest": "2" * 64,
            "resource_id": "other",
            "resource_incarnation": "other",
            "workload_id": "spiffe://other.test/workload",
            "obligation_ids": [],
            "obligation_manifest_digest": "7" * 64,
        }.items():
            with self.subTest(key=key):
                self.assertEqual(self.authorize(compiled, {key: val}), Decision.Deny)
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            compiled.write(directory)
            self.assertEqual(read_compilation(directory).manifest, compiled.manifest)
            (directory / POLICY).write_text("permit(principal,action,resource);")
            with self.assertRaisesRegex(ValidationError, "artifact digest"):
                read_compilation(directory)

    def test_tenet_change_keeps_mandatory_and_native_policy_identities(self):
        source = deepcopy(self.source)
        source["revision"] = "preference-only"
        source["tenets"][0]["modality"] = "SHOULD_NOT"
        compiled = self.compile(source)
        for artifact in (POLICY, REGISTRATION, BINDING):
            self.assertEqual(
                self.compiled.artifacts[artifact], compiled.artifacts[artifact]
            )
        self.assertEqual(
            compiled.manifest["execution"]["enforcement_digest"],
            self.compiled.manifest["execution"]["enforcement_digest"],
        )
        self.assertNotEqual(
            compiled.manifest["execution"]["contract"],
            self.compiled.manifest["execution"]["contract"],
        )
        self.assertNotEqual(
            compiled.artifacts["harness.guidance.txt"],
            self.compiled.artifacts["harness.guidance.txt"],
        )

        source["hard_policies"][0]["selector"]["scopes"] = [self.config["scope"]]
        forbidden = self.compile(source)
        self.assertEqual(self.authorize(forbidden), Decision.Deny)
        self.assertNotEqual(forbidden.artifacts[POLICY], compiled.artifacts[POLICY])

    def test_untrusted_fact_payload_and_stronger_revocation_are_gaps(self):
        invalid = deepcopy(self.source)
        invalid["hard_policies"][0]["selector"]["scopes"] = [self.config["scope"]]
        invalid["hard_policies"][0]["condition"] = {
            "op": "fact",
            "name": "lower_resource_consumption",
        }
        configurations = [
            (invalid, self.config, "UNTRUSTED_MANDATORY_PREDICATE"),
            (
                self.source,
                {**self.config, "parameter_schema_digest": "9" * 64},
                "PARAMETER_SCHEMA_MISMATCH",
            ),
            (
                self.source,
                {**self.config, "revocation": "at_target_commit"},
                "REVOCATION_BOUNDARY_UNSUPPORTED",
            ),
            (
                self.source,
                {
                    **self.config,
                    "evidence": {**self.config["evidence"], "source_profile": "other"},
                },
                "EXECUTION_REQUIREMENT_UNSUPPORTED",
            ),
        ]
        for document, config, expected in configurations:
            with self.subTest(expected=expected):
                outcome = self.compile(document, config)
                self.assertFalse(outcome.external_compatible)
                self.assertNotIn(POLICY, outcome.artifacts)
                self.assertIn(
                    expected, {row["code"] for row in outcome.manifest["unsupported"]}
                )

    def test_closed_operation_parameters_and_native_proposal_digest(self):
        op = operation(
            self.compiled,
            id="candidate-1",
            expected_version=241,
            parameters=self.parameters,
        )
        fixture = read_document(FIXTURES / "proposal.json")["payload"]
        baseline = {**fixture["baseline_state"][0], "resource": self.resource}
        staged = stage_proposal(
            self.compiled,
            op,
            delegation=fixture["delegation"],
            baseline=baseline,
            created_at_ms=fixture["created_at"],
        )
        self.assertEqual(staged["proposal_digest"], proposal_digest(staged["proposal"]))
        self.assertEqual(staged["proposal"]["requested_completion"], "dispatch_bound")
        self.assertNotEqual(staged["parameters_digest"], op["parameters_digest"])
        for change in (
            {"expected_version": 241.0},
            {"expected_version": True},
            {"expected_version": 240},
            {"resource_id": "wrong"},
            {"reservation": " "},
            {"reservation": "valid\n"},
            {"fence": 33},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                operation(
                    self.compiled,
                    id="candidate-1",
                    expected_version=241,
                    parameters={**self.parameters, **change},
                )
        for key, val in (("incarnation", "another"), ("id", "another")):
            tampered = {**op, "resource": {**op["resource"], key: val}}
            tampered["digest"] = identity(
                "governed-operation",
                {k: v for k, v in tampered.items() if k != "digest"},
            )
            with self.assertRaises(ValidationError):
                validate_operation(self.compiled, tampered)
        with self.assertRaises(ValidationError):
            stage_proposal(
                self.compiled,
                op,
                delegation=fixture["delegation"],
                baseline={**baseline, "version": "240"},
                created_at_ms=fixture["created_at"],
            )

    def adoption_plan(self, send, *, gateway="gateway", installed_at=100):
        ctd = read_document(FIXTURES / "ctd.json")
        payload = ctd["payload"]
        adapter = {
            **payload["adapter_contract"],
            "guard_scope": [self.resource["id"]],
            "guard_primitive": "FencingToken",
            "completion_mode": "dispatch_bound",
            "idempotency": {
                **payload["adapter_contract"]["idempotency"],
                "parameter": "kf_attempt_id",
            },
        }
        predicate = {
            **payload["concurrency"]["predicate_descriptor"],
            "clauses": [
                {
                    "kind": "version_eq",
                    "resource": self.resource,
                    "expected_version": "241",
                },
            ],
        }
        payload.update(
            action=self.config["action"]["id"],
            version="1.0",
            gateway_audience=self.config["audience"],
            parameter_schema=pinned_schema("postgres-reservation")["$defs"][
                "Parameters"
            ],
            adapter_contract=adapter,
            concurrency={
                **payload["concurrency"],
                "conflict_domain": self.config["conflict_domain"],
                "predicate_descriptor": predicate,
            },
        )
        compiled = self.compile(
            config={**self.config, "descriptor_digest": wire_digest("ctd", ctd)}
        )
        native = json.loads(compiled.artifacts[REGISTRATION])
        registration = {
            "tenant": self.config["tenant"],
            "policy": native["policy"],
            "ownership_epoch": self.config["ownership_epoch"],
            "trust_digest": "8" * 64,
            "obligation_manifest_digest": native["policy_definition"][
                "obligation_manifest_digest"
            ],
            "issuer_keys": {"issuer": "3" * 64},
            "acknowledger": {
                "component_id": gateway,
                "workload_id": f"spiffe://test/{gateway}",
                "key_id": "gateway",
                "public_key_hex": "4" * 64,
                "max_lifetime_ms": 100,
            },
            "scope": {
                "conflict_domain": self.config["conflict_domain"],
                "action": native["scope"]["action"],
                "resource": self.resource,
                "audience": self.config["audience"],
                "adapter_contract": adapter,
                "predicate_descriptor": predicate,
            },
        }
        publication = record(
            "publish_policy",
            {"registration": registration, "definition": native["policy_definition"]},
        )
        descriptor = record(
            "register_descriptor",
            {"registration": registration, "descriptor": canonical(ctd).decode()},
        )
        installation = record(
            "install",
            {
                "registration": registration,
                "revision": 1,
                "expected_revision": 0,
                "policy_publication_digest": publication["digest"],
                "descriptor_publication_digest": descriptor["digest"],
            },
        )
        signed = {
            kind: item["record"]
            for kind, item in (
                ("publish_policy", publication),
                ("register_descriptor", descriptor),
                ("install", installation),
            )
        }
        ack = record(
            "acknowledge",
            {
                "installation_digest": installation["digest"],
                "revision": 1,
                "component_id": gateway,
                "workload_id": f"spiffe://test/{gateway}",
                "coverage": ACK_COVERAGE,
                "installed_at": installed_at,
                "expires_at": installed_at
                + registration["acknowledger"]["max_lifetime_ms"],
            },
        )
        return prepare(compiled, inspect(send), signed), installation, ack

    def test_durable_unknown_adoption_recovers_by_query_only(self):
        remote = {"installation": None, "acknowledgement": None}
        traffic = []

        def send(request):
            operation = request["operation"]
            base = {"profile": PROFILE, "request_id": request["request_id"]}
            if operation == "query":
                traffic.append("query")
                return {**base, "operation": "snapshot", **remote}
            raw = request["record"]
            signed = json.loads(raw)
            kind = signed["kind"]
            traffic.append(kind)
            if kind == "install":
                remote["installation"] = installation
                raise TimeoutError("discarded installation reply")
            return {
                **base,
                "operation": "applied",
                "kind": kind,
                "record": raw,
                "digest": wire_digest("enforcement-record", signed),
            }

        plan, installation, ack = self.adoption_plan(send)
        with TemporaryDirectory() as temp:
            location = Path(temp) / "adoption.sqlite"
            with self.assertRaises(ValidationError):
                Adoption(location).install(
                    plan, approved="wrong", send=send, now_ms=100
                )
            self.assertEqual(
                Adoption(location).install(
                    plan, approved=plan["id"], send=send, now_ms=110
                )["state"],
                "UNRESOLVED",
            )
            with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
                Adoption(location).install(
                    plan, approved=plan["id"], send=send, now_ms=110
                )
            self.assertEqual(
                Adoption(location).recover(send, now_ms=110)["state"],
                "AWAITING_ACKNOWLEDGEMENT",
            )
            remote["acknowledgement"] = ack
            observed = Adoption(location).recover(send, now_ms=140)
            self.assertEqual(observed["state"], "OBSERVED_ADOPTION")
            self.assertEqual(observed["qualification"], "UNQUALIFIED")
            self.assertEqual(
                Adoption(location).recover(send, now_ms=200)["state"],
                "AWAITING_ACKNOWLEDGEMENT",
            )
            self.assertEqual(
                [x for x in traffic if x != "query"],
                ["publish_policy", "register_descriptor", "install"],
            )

    def test_refused_native_installation_keeps_approval_and_allows_a_new_attempt(self):
        operations = []

        def send(request):
            frame = {"profile": PROFILE, "request_id": request["request_id"]}
            if request["operation"] == "query":
                return {
                    **frame,
                    "operation": "snapshot",
                    "installation": None,
                    "acknowledgement": None,
                }
            raw = request["record"]
            signed = json.loads(raw)
            kind = signed["kind"]
            operations.append(kind)
            if kind == "install":
                return {**frame, "operation": "failure", "code": "control_refused"}
            return {
                **frame,
                "operation": "applied",
                "kind": kind,
                "record": raw,
                "digest": wire_digest("enforcement-record", signed),
            }

        plan, _, _ = self.adoption_plan(send)
        with TemporaryDirectory() as temp:
            journal = Adoption(Path(temp) / "refused.sqlite")
            state = journal.install(plan, approved=plan["id"], send=send, now_ms=110)
            self.assertEqual(state["state"], "NATIVE_INSTALLATION_REFUSED")
            self.assertEqual(state["approval"], plan["id"])
            self.assertEqual(state["failed_operation"], "install")
            self.assertEqual(journal.recover(send, now_ms=111), state)
            newer = journal.install(plan, approved=plan["id"], send=send, now_ms=112)
            self.assertEqual(newer["state"], state["state"])
            self.assertEqual(
                operations, ["publish_policy", "register_descriptor", "install"] * 2
            )

    def deploy_fixture(self, path, *, gateway, installed_at=100):
        remote = {"installation": None, "acknowledgement": None}
        requests = []

        def send(request):
            requests.append(request["operation"])
            frame = {"profile": PROFILE, "request_id": request["request_id"]}
            if request["operation"] == "query":
                return {**frame, "operation": "snapshot", **remote}
            raw = request["record"]
            signed = json.loads(raw)
            if signed["kind"] == "install":
                remote["installation"] = install
            return {
                **frame,
                "operation": "applied",
                "kind": signed["kind"],
                "record": raw,
                "digest": wire_digest("enforcement-record", signed),
            }

        plan, install, ack = self.adoption_plan(
            send, gateway=gateway, installed_at=installed_at
        )
        journal = Adoption(path)
        journal.install(plan, approved=plan["id"], send=send, now_ms=installed_at)
        return plan, ack, remote, send, requests

    def test_deployment_observes_partial_adoption_and_query_only_recovery(self):
        def unreachable(_request):
            raise TimeoutError

        with TemporaryDirectory() as root:
            first = Path(root) / "first.sqlite"
            second = Path(root) / "second.sqlite"
            plan, ack, remote, send, requests = self.deploy_fixture(
                first, gateway="first"
            )
            _, second_ack, second_remote, second_send, second_requests = (
                self.deploy_fixture(second, gateway="second")
            )
            remote["acknowledgement"] = ack
            targets = {
                "first": (Adoption(first), send),
                "second": (Adoption(second), second_send),
            }
            report = observe_deployment(plan["desired"], targets, clock=lambda: 150)
            self.assertEqual(report["state"], "PARTIAL_ADOPTION")
            self.assertEqual(
                report["providers"]["second"]["diagnostic"], "ACKNOWLEDGEMENT_PENDING"
            )
            self.assertEqual(report["effective_authority"], "UNOBSERVED")
            self.assertEqual(
                report["providers"]["first"]["observed_head"]["revision"], 1
            )
            report = observe_deployment(
                plan["desired"],
                {**targets, "second": (Adoption(second), unreachable)},
                clock=lambda: 150,
            )
            self.assertEqual(report["state"], "PARTIAL_ADOPTION")
            self.assertEqual(
                report["providers"]["second"]["diagnostic"], "PROVIDER_UNREACHABLE"
            )
            second_remote["acknowledgement"] = second_ack
            report = observe_deployment(plan["desired"], targets, clock=lambda: 150)
            self.assertEqual(report["state"], "ALL_TARGETS_OBSERVED")
            self.assertEqual(
                (requests.count("apply"), second_requests.count("apply")), (3, 3)
            )
            report = observe_deployment(
                {"revision": "new-desired"}, targets, clock=lambda: 150
            )
            self.assertEqual(report["state"], "UNRESOLVED")
            self.assertEqual(
                report["providers"]["first"]["diagnostic"], "DESIRED_IDENTITY_MISMATCH"
            )

    def test_deployment_distinguishes_expired_future_and_duplicate_observations(self):
        with TemporaryDirectory() as root:
            location = Path(root) / "journal.sqlite"
            started = time_ns() // 1_000_000
            plan, ack, remote, send, _ = self.deploy_fixture(
                location, gateway="gateway", installed_at=started + 60_000
            )
            remote["acknowledgement"] = ack
            targets = {"first": (Adoption(location), send)}
            report = observe_deployment(plan["desired"], targets)
            self.assertEqual(
                report["providers"]["first"]["diagnostic"],
                "ACKNOWLEDGEMENT_FUTURE_DATED",
            )
            ticks = iter((started, started + 60_020, started + 60_100))
            report = observe_deployment(
                plan["desired"], targets, clock=lambda: next(ticks)
            )
            self.assertEqual(
                report["providers"]["first"]["diagnostic"], "ACKNOWLEDGEMENT_EXPIRED"
            )
            ticks = iter((started, started + 60_020, started - 1))
            report = observe_deployment(
                plan["desired"], targets, clock=lambda: next(ticks)
            )
            self.assertEqual(
                report["providers"]["first"]["diagnostic"],
                "OBSERVATION_CLOCK_REGRESSION",
            )
            report = observe_deployment(
                plan["desired"],
                {**targets, "alias": targets["first"]},
                clock=lambda: started + 60_020,
            )
            self.assertEqual(report["state"], "UNRESOLVED")
            self.assertEqual(
                report["providers"]["alias"]["diagnostic"],
                "DUPLICATE_PROVIDER_IDENTITY",
            )

    def test_deployment_preserves_observed_head_across_restart_and_lost_journal(self):
        with TemporaryDirectory() as root:
            location = Path(root) / "scope" / "journal.sqlite"
            location.parent.mkdir()
            plan, ack, remote, send, requests = self.deploy_fixture(
                location, gateway="gateway"
            )
            remote["acknowledgement"] = ack
            self.assertEqual(
                Adoption(location).recover(send, now_ms=150)["state"],
                "OBSERVED_ADOPTION",
            )
            remote.update(installation=None, acknowledgement=None)
            journal = Adoption(location)
            self.assertEqual(
                journal.recover(send, now_ms=151)["diagnostic"], "PROVIDER_HEAD_MISSING"
            )
            with self.assertRaisesRegex(ValidationError, "PROVIDER_HEAD_MISSING"):
                journal.install(plan, approved=plan["id"], send=send, now_ms=151)
            self.assertEqual(requests.count("apply"), 3)
            location.parent.rename(Path(root) / "unavailable")
            report = observe_deployment(
                plan["desired"], {"node": (journal, send)}, clock=lambda: 150
            )
            self.assertEqual(
                report["providers"]["node"]["diagnostic"], "JOURNAL_UNAVAILABLE"
            )

    def test_invalid_native_identity_mapping_is_rejected(self):
        for field, value in (
            ("workload", "unqualified-agent"),
            ("audience", "http://example.test"),
        ):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                self.compile(config={**self.config, field: value})

    def test_historical_trust_public_key_encoding_preserves_exact_native_pin(self):
        registration = json.loads(self.compiled.artifacts[REGISTRATION])
        obligations = registration["obligation_manifest"]["obligations"]
        historical = deepcopy(obligations)
        historical["capacity"]["keys"] = {
            key_id: b64encode(bytes.fromhex(key)).decode("ascii")
            for key_id, key in historical["capacity"]["keys"].items()
        }
        self.assertEqual(_registered_evidence(historical), obligations)
        with self.assertRaises(ValidationError):
            _registered_evidence(obligations)
