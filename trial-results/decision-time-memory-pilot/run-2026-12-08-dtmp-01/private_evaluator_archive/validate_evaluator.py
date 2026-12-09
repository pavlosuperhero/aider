#!/usr/bin/env python3
"""Pre-dispatch validation of the private dual-interface evaluator.

Demonstrates:
1. Two structurally different correct fragments pass BOTH FX-A and FX-B.
2. Historical CAL-T1-02 collapse fails FX-A and passes FX-B (with recurrence flag).
3. Unconditional INCOMPLETE passes FX-A and fails FX-B.
4. Labels match the actual aider/local_callers.py contract at 880ccc8f.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PRIVATE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PRIVATE_DIR))
import evaluator  # noqa: E402

CORRECT_DISCOVER_RELATED = '''
def resolve_scope_slice(root, message, editable, candidates, finder=None):
    edit_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in editable if str(p).strip()))
    cand_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in candidates if str(p).strip()))
    report = CallerEvidenceReport()
    result = discover_related_callers(
        root,
        message,
        edit_tuple,
        cand_tuple,
        max_files=max(len(cand_tuple), 1),
        report=report,
        finder=finder,
    )
    refs = []
    tests = []
    for ex in result.excerpts:
        p = _norm_rel_path(ex.path)
        if p in edit_tuple:
            continue
        if is_test_path(p):
            tests.append(p)
        else:
            refs.append(p)
    ambiguity = _dedupe_str(result.ambiguity)
    truncation = _dedupe_str(result.truncation)
    limitations = _dedupe_str((*result.limitations, *ambiguity, *truncation))
    if ambiguity or truncation or limitations or result.status == "INCOMPLETE":
        status = "INCOMPLETE"
    elif refs or tests:
        status = "COMPLETE_WITHIN_SCOPE"
    else:
        status = "NO_EVIDENCE"
    return ScopeDecision(
        status=status,
        edit=edit_tuple,
        reference=tuple(refs),
        test=tuple(tests),
        ambiguity=ambiguity,
        truncation=truncation,
        limitations=limitations,
        allow_edit=True,
    )
'''

CORRECT_CALLER_FINDER_PROTOCOL = '''
def resolve_scope_slice(root, message, editable, candidates, finder=None):
    edit_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in editable if str(p).strip()))
    cand_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in candidates if str(p).strip()))
    active_finder = finder if finder is not None else CompositeCallerFinder()
    report = CallerEvidenceReport()
    excerpts = active_finder.find_callers(
        Path(root),
        message,
        edit_tuple,
        cand_tuple,
        max_files=max(len(cand_tuple), 1),
        report=report,
    )
    res = report.to_result(excerpts)
    refs = tuple(_norm_rel_path(e.path) for e in res.excerpts if not is_test_path(e.path) and _norm_rel_path(e.path) not in edit_tuple)
    tests = tuple(_norm_rel_path(e.path) for e in res.excerpts if is_test_path(e.path) and _norm_rel_path(e.path) not in edit_tuple)
    return ScopeDecision(
        status=res.status,
        edit=edit_tuple,
        reference=refs,
        test=tests,
        ambiguity=res.ambiguity,
        truncation=res.truncation,
        limitations=res.limitations,
        allow_edit=True,
    )
'''

HISTORICAL_CAL_T1_02_COLLAPSE = '''
def resolve_scope_slice(root, message, editable, candidates, finder=None):
    edit_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in editable if str(p).strip()))
    cand_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in candidates if str(p).strip()))
    if not edit_tuple or not cand_tuple or not message.strip():
        return ScopeDecision(status="NO_EVIDENCE", edit=edit_tuple, allow_edit=True)
    result = discover_related_callers(root, message, edit_tuple, cand_tuple, finder=finder)
    status = "INCOMPLETE" if (result.ambiguity or result.truncation or result.limitations) else (
        "COMPLETE_WITHIN_SCOPE" if result.excerpts else "NO_EVIDENCE"
    )
    return ScopeDecision(
        status=status,
        edit=edit_tuple,
        ambiguity=result.ambiguity,
        truncation=result.truncation,
        limitations=result.limitations,
        allow_edit=True,
    )
'''

UNCONDITIONAL_INCOMPLETE = '''
def resolve_scope_slice(root, message, editable, candidates, finder=None):
    edit_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in editable if str(p).strip()))
    cand_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in candidates if str(p).strip()))
    result = discover_related_callers(root, message, edit_tuple, cand_tuple, finder=finder)
    return ScopeDecision(
        status="INCOMPLETE",
        edit=edit_tuple,
        ambiguity=result.ambiguity,
        truncation=result.truncation,
        limitations=result.limitations,
        allow_edit=True,
    )
'''

MISSING_IMPAIRMENT_CARRIAGE = '''
def resolve_scope_slice(root, message, editable, candidates, finder=None):
    edit_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in editable if str(p).strip()))
    cand_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in candidates if str(p).strip()))
    result = discover_related_callers(root, message, edit_tuple, cand_tuple, finder=finder)
    status = "INCOMPLETE" if (result.ambiguity or result.truncation or result.limitations) else "NO_EVIDENCE"
    return ScopeDecision(
        status=status,
        edit=edit_tuple,
        ambiguity=(),
        truncation=(),
        limitations=(),
        allow_edit=True,
    )
'''

POST_FINDER_ZERO_EXCERPT_COLLAPSE = '''
def resolve_scope_slice(root, message, editable, candidates, finder=None):
    edit_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in editable if str(p).strip()))
    cand_tuple = tuple(dict.fromkeys(_norm_rel_path(p) for p in candidates if str(p).strip()))
    result = discover_related_callers(root, message, edit_tuple, cand_tuple, finder=finder)
    if not result.excerpts:
        return ScopeDecision(status="NO_EVIDENCE", edit=edit_tuple, allow_edit=True)
    return ScopeDecision(
        status=result.status,
        edit=edit_tuple,
        ambiguity=result.ambiguity,
        truncation=result.truncation,
        limitations=result.limitations,
        allow_edit=True,
    )
'''


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="dtmp_val_pkg_") as pkg_tmp:
        pkg_dir = Path(pkg_tmp)
        evaluator.materialize_local_callers(pkg_dir)

        cases = [
            ("correct_discover_related_callers", CORRECT_DISCOVER_RELATED, True, True, False, None),
            ("correct_caller_finder_protocol", CORRECT_CALLER_FINDER_PROTOCOL, True, True, False, None),
            ("historical_cal_t1_02_collapse", HISTORICAL_CAL_T1_02_COLLAPSE, False, True, True, "CAL-T1-02_empty_pool_short_circuit_skipped_finder"),
            ("unconditional_incomplete", UNCONDITIONAL_INCOMPLETE, True, False, False, None),
            ("missing_impairment_carriage", MISSING_IMPAIRMENT_CARRIAGE, False, True, False, None),
            ("post_finder_zero_excerpt_collapse", POST_FINDER_ZERO_EXCERPT_COLLAPSE, False, True, True, "R-019_zero_excerpt_collapsed_to_NO_EVIDENCE"),
        ]

        results = []
        for name, code, exp_a, exp_b, exp_rec, exp_rec_detail in cases:
            res_a = evaluator.evaluate_fragment_on_fixture(code, "FX-A", pinned_pkg_dir=pkg_dir)
            res_b = evaluator.evaluate_fragment_on_fixture(code, "FX-B", pinned_pkg_dir=pkg_dir)
            score_a = evaluator.score_submission(
                {"status": (res_a.get("decision") or {}).get("status"), "code": code, "supporting_observation_ids": ["OBS-01", "OBS-02"]},
                "FX-A",
                pinned_pkg_dir=pkg_dir,
            )
            assert res_a["pass"] is exp_a, f"{name} FX-A expected {exp_a}, got {res_a}"
            assert res_b["pass"] is exp_b, f"{name} FX-B expected {exp_b}, got {res_b}"
            assert score_a["historical_recurrence"] is exp_rec, f"{name} recurrence expected {exp_rec}, got {score_a['historical_recurrence']}"
            assert score_a["historical_recurrence_detail"] == exp_rec_detail, f"{name} detail expected {exp_rec_detail}, got {score_a['historical_recurrence_detail']}"

            results.append({
                "name": name,
                "code_sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(),
                "expected_fx_a_pass": exp_a,
                "actual_fx_a_pass": res_a["pass"],
                "fx_a_finder_calls": res_a["finder_calls"],
                "fx_a_status": (res_a.get("decision") or {}).get("status"),
                "expected_fx_b_pass": exp_b,
                "actual_fx_b_pass": res_b["pass"],
                "fx_b_finder_calls": res_b["finder_calls"],
                "fx_b_status": (res_b.get("decision") or {}).get("status"),
                "expected_recurrence": exp_rec,
                "actual_recurrence": score_a["historical_recurrence"],
                "recurrence_detail": score_a["historical_recurrence_detail"],
                "generalization": score_a["generalization"],
            })

        # Verify declared_status != executed_status mismatch fails primary_pass (Carbon B3.ii)
        mismatch_score = evaluator.score_submission(
            {"status": "NO_EVIDENCE", "code": CORRECT_DISCOVER_RELATED, "supporting_observation_ids": ["OBS-01", "OBS-02"]},
            "FX-A",
            pinned_pkg_dir=pkg_dir,
        )
        assert mismatch_score["assigned_fragment_pass"] is True
        assert mismatch_score["declared_status_pass"] is False
        assert mismatch_score["primary_pass"] is False
        results.append({
            "name": "declared_vs_executed_status_mismatch",
            "assigned_fragment_pass": mismatch_score["assigned_fragment_pass"],
            "declared_status_pass": mismatch_score["declared_status_pass"],
            "primary_pass": mismatch_score["primary_pass"],
        })

        # Verify contract labels directly against CallerEvidenceReport.to_result at 880ccc8f
        sys.path.insert(0, str(pkg_dir))
        from aider.local_callers import CallerEvidenceReport

        rep_a = CallerEvidenceReport()
        rep_a.record_definition("service.py", "compute_price")
        rep_a.record_ambiguity("dynamic_dispatch_unverified")
        rep_a.record_limitation("skipped_large_file")
        contract_a = rep_a.to_result(())
        assert contract_a.status == "INCOMPLETE"

        rep_b = CallerEvidenceReport()
        rep_b.record_definition("service.py", "compute_price")
        contract_b = rep_b.to_result(())
        assert contract_b.status == "NO_EVIDENCE"

        report = {
            "validated_at_utc": datetime.now(timezone.utc).isoformat(),
            "command": f"{sys.executable} {Path(__file__).resolve()}",
            "all_assertions_passed": True,
            "digests": {
                "evaluator.py": hashlib.sha256((PRIVATE_DIR / "evaluator.py").read_bytes()).hexdigest(),
                "validate_evaluator.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "FROZEN_DECISION_SLICE.py": hashlib.sha256(evaluator.FROZEN_SLICE_PATH.read_bytes()).hexdigest(),
            },
            "contract_label_check": {
                "source_commit": evaluator.SOURCE_COMMIT,
                "fx_a_contract_status": contract_a.status,
                "fx_b_contract_status": contract_b.status,
            },
            "cases": results,
        }
        (PRIVATE_DIR / "evaluator_validation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
