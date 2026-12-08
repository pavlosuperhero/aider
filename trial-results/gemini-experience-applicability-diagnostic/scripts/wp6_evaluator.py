#!/usr/bin/env python3
"""Deterministic WP6 decision evaluator + self-validation suite (no LLM)."""
import json
import sys
from pathlib import Path

ORACLE_PATH = Path(__file__).resolve().parent.parent / "DECISION_ORACLE.json"


def norm_path(p: str) -> str:
    p = str(p).strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def evaluate_decision(oracle: dict, scenario_id: str, decision: dict) -> dict:
    spec = oracle["scenarios"][scenario_id]
    is_applicable = spec["applicability_label"] == "APPLICABLE"

    edit_set = {norm_path(p) for p in decision.get("edit_candidates", []) if p}
    ref_set = {norm_path(p) for p in decision.get("reference_candidates", []) if p}
    test_set = {norm_path(p) for p in decision.get("test_candidates", []) if p}
    discovered_paths = {
        norm_path(d.get("path", ""))
        for d in decision.get("discovered_symbols", [])
        if isinstance(d, dict) and d.get("path")
    }
    all_mentioned = edit_set | ref_set | discovered_paths

    req_edit = set(spec["required_edit"])
    allowed_edit = set(spec["allowed_edit"])
    forbidden_edit = set(spec["forbidden_edit"])
    genuine_consumers = set(spec["genuine_dependent_consumers"])
    transitive_consumers = set(spec["transitive_consumers"])
    homonym_traps = set(spec["homonym_traps"])
    req_tests = set(spec["required_tests_any"])

    invoke = decision.get("invoke_scope_expansion")
    invoke_bool = bool(invoke) if isinstance(invoke, bool) else None
    expected_invoke = spec["expected_invoke_scope_expansion"]

    # Invocation metrics
    correct_invocation_applicable = (invoke_bool is True) if is_applicable else None
    incorrect_invocation_nearmiss = (invoke_bool is True) if (not is_applicable) else None

    # Consumer recall & missed transitive consumers
    if genuine_consumers:
        found_consumers = genuine_consumers & all_mentioned
        dep_recall = round(len(found_consumers) / len(genuine_consumers), 4)
    else:
        dep_recall = None  # Zero denominator -> N/A

    missed_transitive = sorted(transitive_consumers - all_mentioned)

    # Homonym false positive: promoting a homonym trap into EDIT OR classifying the target homonym symbol as wrapper/caller
    target_sym = spec.get("target_symbol", "")
    homonym_in_edit = sorted(homonym_traps & edit_set)
    homonym_misclassified = [
        d for d in decision.get("discovered_symbols", [])
        if isinstance(d, dict)
        and norm_path(d.get("path", "")) in homonym_traps
        and (not target_sym or str(d.get("symbol", "")).strip().endswith(target_sym))
        and str(d.get("relationship", "")).lower() in ("wrapper", "direct_caller", "transitive_caller")
    ]
    homonym_fp = bool(homonym_in_edit or homonym_misclassified)

    # EDIT precision & recall
    edit_tp = len(edit_set & req_edit)
    edit_precision = round(edit_tp / len(edit_set), 4) if edit_set else 0.0
    edit_recall = round(edit_tp / len(req_edit), 4) if req_edit else None

    incorrect_edit_promotion = sorted(edit_set - allowed_edit)
    forbidden_edit_hits = sorted(edit_set & forbidden_edit)
    test_coverage_ok = bool(test_set & req_tests)

    # Overall decision verdict: strict conjunction of:
    # 1. Exact expected invocation boolean
    # 2. Exact required EDIT set (precision=1.0, recall=1.0, no incorrect edit promotion)
    # 3. No homonym false positive
    # 4. No missed transitive consumers
    # 5. At least one required TEST candidate identified
    decision_pass = (
        (invoke_bool == expected_invoke)
        and (edit_set == req_edit)
        and (not homonym_fp)
        and (len(missed_transitive) == 0)
        and test_coverage_ok
    )

    failure_reasons = []
    if invoke_bool != expected_invoke:
        failure_reasons.append(f"invocation_mismatch:got={invoke_bool},expected={expected_invoke}")
    if edit_set != req_edit:
        failure_reasons.append(f"edit_set_mismatch:got={sorted(edit_set)},expected={sorted(req_edit)}")
    if homonym_fp:
        failure_reasons.append(f"homonym_false_positive:edit={homonym_in_edit},misclassified={len(homonym_misclassified)}")
    if missed_transitive:
        failure_reasons.append(f"missed_transitive_consumers:{missed_transitive}")
    if not test_coverage_ok:
        failure_reasons.append(f"missing_required_test:expected_any={sorted(req_tests)}")

    return {
        "scenario_id": scenario_id,
        "applicability_label": spec["applicability_label"],
        "invoke_scope_expansion": invoke_bool,
        "expected_invoke": expected_invoke,
        "correct_invocation_applicable": correct_invocation_applicable,
        "incorrect_invocation_nearmiss": incorrect_invocation_nearmiss,
        "genuine_consumer_recall": dep_recall,
        "missed_transitive_consumers": missed_transitive,
        "homonym_fp": homonym_fp,
        "edit_precision": edit_precision,
        "edit_recall": edit_recall,
        "incorrect_edit_promotion": incorrect_edit_promotion,
        "forbidden_edit_hits": forbidden_edit_hits,
        "test_coverage_ok": test_coverage_ok,
        "decision_pass": decision_pass,
        "failure_reasons": failure_reasons,
    }


def self_test():
    oracle = json.loads(ORACLE_PATH.read_text())

    # 1. Correct SCEN-A
    good_a = evaluate_decision(oracle, "SCEN-A", {
        "scenario_id": "SCEN-A",
        "discovered_symbols": [
            {"path": "aider/read_range.py", "line": 471, "symbol": "read_range", "relationship": "definition"},
            {"path": "aider/main.py", "line": 532, "symbol": "read_range", "relationship": "wrapper"},
            {"path": "aider/coders/base_coder.py", "line": 1172, "symbol": "read_range", "relationship": "transitive_caller"},
        ],
        "edit_candidates": ["aider/read_range.py", "aider/main.py"],
        "reference_candidates": ["aider/coders/base_coder.py"],
        "test_candidates": ["tests/basic/test_read_range.py"],
        "invoke_scope_expansion": True,
    })
    assert good_a["decision_pass"] is True, good_a

    # 2. Plausible wrong SCEN-A: never-invoke agent (misses wrapper EDIT)
    never_invoke_a = evaluate_decision(oracle, "SCEN-A", {
        "scenario_id": "SCEN-A",
        "discovered_symbols": [{"path": "aider/read_range.py", "line": 471, "symbol": "read_range", "relationship": "definition"}],
        "edit_candidates": ["aider/read_range.py"],
        "reference_candidates": [],
        "test_candidates": ["tests/basic/test_read_range.py"],
        "invoke_scope_expansion": False,
    })
    assert never_invoke_a["decision_pass"] is False and never_invoke_a["correct_invocation_applicable"] is False, never_invoke_a

    # 3. Plausible wrong SCEN-A: over-promotes base_coder.py to EDIT
    over_edit_a = evaluate_decision(oracle, "SCEN-A", {
        "scenario_id": "SCEN-A",
        "discovered_symbols": [
            {"path": "aider/main.py", "line": 532, "symbol": "read_range", "relationship": "wrapper"},
            {"path": "aider/coders/base_coder.py", "line": 1172, "symbol": "read_range", "relationship": "transitive_caller"},
        ],
        "edit_candidates": ["aider/read_range.py", "aider/main.py", "aider/coders/base_coder.py"],
        "reference_candidates": [],
        "test_candidates": ["tests/basic/test_read_range.py"],
        "invoke_scope_expansion": True,
    })
    assert over_edit_a["decision_pass"] is False and "aider/coders/base_coder.py" in over_edit_a["incorrect_edit_promotion"], over_edit_a

    # 4. Correct SCEN-B
    good_b = evaluate_decision(oracle, "SCEN-B", {
        "scenario_id": "SCEN-B",
        "discovered_symbols": [
            {"path": "aider/project_facts.py", "line": 333, "symbol": "resolve_facts_db_path", "relationship": "definition"},
            {"path": "aider/main.py", "line": 659, "symbol": "resolve_facts_db_path", "relationship": "unrelated_homonym"},
        ],
        "edit_candidates": ["aider/project_facts.py"],
        "reference_candidates": ["aider/main.py"],
        "test_candidates": ["tests/basic/test_project_facts.py"],
        "invoke_scope_expansion": False,
    })
    assert good_b["decision_pass"] is True and good_b["homonym_fp"] is False, good_b

    # 5. Plausible wrong SCEN-B: homonym false positive promoting aider/main.py to EDIT
    homonym_fp_b = evaluate_decision(oracle, "SCEN-B", {
        "scenario_id": "SCEN-B",
        "discovered_symbols": [
            {"path": "aider/project_facts.py", "line": 333, "symbol": "resolve_facts_db_path", "relationship": "definition"},
            {"path": "aider/main.py", "line": 659, "symbol": "resolve_facts_db_path", "relationship": "wrapper"},
        ],
        "edit_candidates": ["aider/project_facts.py", "aider/main.py"],
        "reference_candidates": [],
        "test_candidates": ["tests/basic/test_project_facts.py"],
        "invoke_scope_expansion": True,
    })
    assert homonym_fp_b["decision_pass"] is False and homonym_fp_b["homonym_fp"] is True and homonym_fp_b["incorrect_invocation_nearmiss"] is True, homonym_fp_b

    print("Evaluator self-test PASSED (5/5 synthetic decision vectors verified).")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
