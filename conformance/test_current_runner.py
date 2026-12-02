"""Regression checks for the current portable conformance envelope."""

import sys
import unittest

from current import run


class CurrentRunnerTests(unittest.TestCase):
    def test_response_identity_and_nested_json_types_are_required(self):
        spec, _ = run.load()
        vector = {
            "id": "sentinel",
            "profile": "CORE",
            "category": "PURE",
            "requirements": ["D08-001"],
            "input": {"scenario": "fixture"},
            "expected": {"detail": [True]},
        }
        stub = (
            "import json,sys; req=json.load(sys.stdin); "
            "assert 'expected' not in req; "
            "print(json.dumps({'id':req['id'],'protocol':req['protocol'],"
            "'status':'OK','observed':{'detail':[1]}}))"
        )
        failure = run.execute(spec, vector, [sys.executable, "-c", stub], 5)
        self.assertEqual(failure["status"], "FAILED")
        self.assertIn("detail", failure["differences"])
        stub = stub.replace("'id':req['id']", "'id':'other'").replace("[1]", "[True]")
        self.assertIn(
            "request protocol and ID",
            run.execute(spec, vector, [sys.executable, "-c", stub], 5)["reason"],
        )

    def test_mutant_admitting_new_liability_during_draining_fails(self):
        spec, vectors = run.load()
        vector = next(row for row in vectors if row["id"] == "drain-recovery-bound")
        mutant = (
            "import json,sys; req=json.load(sys.stdin); "
            "print(json.dumps({'id':req['id'],'protocol':req['protocol'],'status':'OK','observed':"
            "{'statuses':['RESERVED','PENDING','COMMITTED','DRAINING','RESERVED','REFUSED','RECOVERED','REPLAY'],"
            "'liability':1,'capacity':2,'credit':4,'draining':False}}))"
        )
        self.assertIn(
            "liability",
            run.execute(spec, vector, [sys.executable, "-c", mutant], 5)["differences"],
        )
