"""Exercise the signed settlement CLI against isolated consumer journals."""

import io
import json
import sqlite3
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.adapters.kedgeflow.composition import EffectJournal
from kedgespec.adapters.kedgeflow.duties import ExternalDuties
from kedgespec.cli import main
from kedgespec.execution.profiles import identity
from kedgespec.lifecycle.team import crypto, now_ms, sign
from kedgespec.lifecycle.workspace import write_json
from kedgespec.serialization import ValidationError, canonical_json


class Settlement(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.journal = EffectJournal(root / "consumer.sqlite")
        self.trust = root / "trust.json"
        self.alt = root / "other.json"
        self.proof = root / "proof.json"
        self.key = crypto()[0].generate()
        scope = {
            "tenant": "sandbox",
            "rule": "review",
            "outcome": "reviewed",
            "responsible": "auditor",
        }
        self.policy = {
            "revoked": [],
            "keys": {
                "reviewer": {
                    "public": self.key.public_key().public_bytes_raw().hex(),
                    "role": "fulfiller",
                    "environments": ["prod", "stage"],
                    "scopes": [scope],
                }
            },
        }
        for path in (self.trust, self.alt):
            write_json(path, self.policy)
        start = now_ms()
        self.duty = {
            **{k: v for k, v in scope.items() if k != "tenant"},
            "operation": "original",
            "trigger": "event",
            "occurred_at_ms": start,
            "due_at_ms": start + 60000,
            "violation_disposition": "operator_review",
        }
        self.identifier = identity("external-effect-duty", self.duty)
        self.service = ExternalDuties(self.journal, self.trust, "prod")

    def deliver(self):
        # Only the stored columns used by settlement. The SQL campaign tests
        # ingestion, native lineage and the cursor with the provider.
        event = {
            "id": "event",
            "tenant": "sandbox",
            "native_receipt": {"status": "committed"},
        }
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute(
                "INSERT INTO external_operation VALUES (?,?,?,?,?,?)",
                (
                    "original",
                    "proposal",
                    "publication",
                    "slot",
                    "event",
                    canonical_json({"delivery": {"event": event}}),
                ),
            )
            db.execute(
                "INSERT INTO external_duty VALUES (?,?,?)",
                (
                    self.identifier,
                    "original",
                    canonical_json({**self.duty, "id": self.identifier}),
                ),
            )

    def call(self, command, *, env="prod", trust=None, error=None):
        args = ["external-duty", command, "--consumer", str(self.journal.path)]
        if command != "terms":
            args += ["--environment", env, "--trust", str(trust or self.trust)]
        if command != "enroll":
            args.append(self.identifier)
        if command == "fulfill":
            args += ["--proof", str(self.proof)]
        output, diagnostic = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostic):
            status = main(args)
        self.assertEqual(status, 2 if error else 0, diagnostic.getvalue())
        if error:
            self.assertIn(error, diagnostic.getvalue())
            return
        return json.loads(output.getvalue())

    def issue(self, env="prod"):
        now = now_ms()
        proof = sign(
            self.key.private_bytes_raw(),
            "reviewer",
            "fulfiller",
            env,
            self.call("terms")["subject"],
            issued=now,
            expires=now + 30000,
        )
        write_json(self.proof, proof)
        return proof

    def test_no_implicit_enrollment_or_context_substitution(self):
        self.deliver()
        self.issue("stage")
        self.call("fulfill", env="stage", error="enroll before fulfillment")
        self.assertEqual(self.call("enroll"), self.call("enroll"))
        self.call("enroll", env="stage", error="differs from enrollment")
        self.call("fulfill", env="stage", error="differs from enrollment")
        self.call("fulfill", error="invalid signed")
        self.issue()
        self.call("enroll", trust=self.alt, error="differs from enrollment")
        self.call("fulfill", trust=self.alt, error="differs from enrollment")
        self.assertEqual(self.service.sweep()[0]["state"], "PENDING")
        accepted = self.call("fulfill")
        self.assertEqual(accepted["state"], "FULFILLED")
        self.call("fulfill", env="stage", error="differs from enrollment")
        self.assertEqual(self.call("fulfill"), accepted)

    def test_out_of_order_delivery_and_live_revocation(self):
        self.call("enroll")
        self.deliver()
        proof = self.issue()
        # Another consumer has the same enrollment but its delivery is delayed.
        delayed = EffectJournal(self.journal.path.with_name("delayed.sqlite"))
        consumer = ExternalDuties(delayed, self.trust, "prod")
        consumer.enroll()
        with self.assertRaisesRegex(ValidationError, "has not arrived"):
            consumer.fulfill(self.identifier, proof)
        self.assertEqual(consumer.sweep(), [])
        self.journal = delayed
        self.deliver()
        write_json(self.trust, {**self.policy, "revoked": ["reviewer"]})
        self.call("fulfill", error="invalid signed")
        write_json(self.trust, self.policy)
        accepted = self.call("fulfill")
        write_json(self.trust, {**self.policy, "revoked": ["reviewer"]})
        self.assertEqual(self.call("fulfill"), accepted)
        self.assertEqual(consumer.sweep(), [accepted])

    def test_upgrade_cannot_relabel_accepted_proofs(self):
        self.deliver()
        historical = self.issue()
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute(
                "INSERT INTO external_fulfillment VALUES (?,?,?)",
                (self.identifier, canonical_json(historical), now_ms()),
            )
            db.execute("DROP TABLE external_duty_authority")
        self.call("enroll", env="stage", error="historical fulfillment environment")
        self.call("enroll")
        self.assertEqual(self.call("fulfill")["state"], "FULFILLED")

    def test_rotation_checks_the_resolved_path_and_new_key_scope(self):
        alias = self.trust.with_name("alias.json")
        alias.symlink_to(self.trust)
        self.call("enroll", trust=alias)
        self.deliver()
        self.issue()
        alias.unlink()
        alias.symlink_to(self.alt)
        self.call("fulfill", trust=alias, error="differs from enrollment")
        self.key = crypto()[0].generate()
        actor = self.policy["keys"]["reviewer"]
        actor["public"] = self.key.public_key().public_bytes_raw().hex()
        write_json(self.trust, self.policy)
        self.call("fulfill", error="invalid signed")
        self.issue()
        scopes, actor["scopes"] = actor["scopes"], None
        write_json(self.trust, self.policy)
        self.call("fulfill", error="lacks this historical duty scope")
        actor["scopes"] = scopes
        write_json(self.trust, self.policy)
        self.assertEqual(self.call("fulfill")["state"], "FULFILLED")


if __name__ == "__main__":
    unittest.main()
