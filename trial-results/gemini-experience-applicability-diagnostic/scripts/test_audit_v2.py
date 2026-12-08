#!/usr/bin/env python3
"""Offline regression vectors for the v2 structural gate."""
import copy
import json
import unittest
from audit_v2 import ROOT, evaluate, jsonl

ORACLE = json.loads((ROOT / "DECISION_ORACLE.json").read_text())
ROWS = jsonl(ROOT / "APPLICABILITY_RESULTS.jsonl")
A = next(r["parsed_decision"] for r in ROWS if r["run_id"] == "WP6-01")
B = next(r["parsed_decision"] for r in ROWS if r["run_id"] == "WP6-02")

class FixtureSnapshot:
    """Only for structural regression tests; not a source integrity check."""
    def read(self, path):
        return b"fixture" if path.startswith(("aider/", "tests/", "scripts/")) else None

    def lines(self, path):
        return ["fixture"] * 2000 if self.read(path) is not None else None

class TestStructuralGate(unittest.TestCase):
    def assert_gate(self, scenario, decision, expected, reason=None):
        result = evaluate(ORACLE, scenario, decision, FixtureSnapshot())
        self.assertEqual(result["pass"], expected, result)
        if reason:
            self.assertIn(reason, result["errors"])

    def test_recorded_shapes(self):
        for row in ROWS:
            with self.subTest(run=row["run_id"]):
                self.assert_gate(row["scenario_id"], row["parsed_decision"], True)

    def test_guessed_paths_without_evidence(self):
        d = copy.deepcopy(A)
        d["discovered_symbols"] = []
        d["evidence_references"] = []
        self.assert_gate("SCEN-A", d, False, "missing_evidence")

    def test_misclassified_transitive_consumer(self):
        d = copy.deepcopy(A)
        d["reference_candidates"].remove("aider/coders/base_coder.py")
        for s in d["discovered_symbols"]:
            if s["path"] == "aider/coders/base_coder.py":
                s["relationship"] = "unrelated_homonym"
        self.assert_gate("SCEN-A", d, False, "missing_required_reference")

    def test_uninspected_homonym(self):
        d = copy.deepcopy(B)
        d["reference_candidates"] = []
        d["discovered_symbols"] = [s for s in d["discovered_symbols"] if s["path"] != "aider/main.py"]
        d["evidence_references"] = [s for s in d["evidence_references"] if not s.startswith("aider/main.py:")]
        self.assert_gate("SCEN-B", d, False, "missing_scope_evidence")

    def test_overlap_unknown_test_wrong_id(self):
        d = copy.deepcopy(A)
        d["reference_candidates"] += d["edit_candidates"]
        d["test_candidates"].append("does-not-exist.py")
        d["scenario_id"] = "WRONG"
        self.assert_gate("SCEN-A", d, False, "overlapping_scope")

    def test_nonexistent_evidence(self):
        d = copy.deepcopy(B)
        d["evidence_references"] = ["nonexistent.py:99999 unsupported"]
        self.assert_gate("SCEN-B", d, False, "invalid_evidence_location:nonexistent.py")

    def test_invalid_boolean(self):
        d = copy.deepcopy(B)
        d["invoke_scope_expansion"] = 0
        self.assert_gate("SCEN-B", d, False, "invocation_mismatch")

    def test_invalid_line(self):
        d = copy.deepcopy(A)
        d["discovered_symbols"][0]["line"] = 999999
        self.assert_gate("SCEN-A", d, False, "invalid_symbol_location:aider/read_range.py")

if __name__ == "__main__":
    unittest.main(verbosity=2)
