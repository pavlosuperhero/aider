#!/usr/bin/env python3
"""Deterministic scorer for anonymous submissions under the frozen pilot rules."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = REPO / "trial-results" / "decision-time-memory-pilot" / "run-2026-12-08-dtmp-01"
PRIVATE_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/cfd6a538-08ea-4fef-8c02-b69112d4943e/scratch/dtmp_private")

sys.path.insert(0, str(PRIVATE_DIR))
import evaluator  # noqa: E402


def classify_pair(comp_pass: bool | None, base_pass: bool | None) -> str:
    if comp_pass is None or base_pass is None:
        return "UNSCORABLE"
    if comp_pass and not base_pass:
        return "RESCUE"
    if not comp_pass and base_pass:
        return "HARM"
    if comp_pass and base_pass:
        return "PRESERVATION"
    return "UNRESOLVED"


def main() -> None:
    sub_map = json.loads((PRIVATE_DIR / "submission_map.json").read_text(encoding="utf-8"))
    ledger = [json.loads(l) for l in (RUN_DIR / "LEDGER.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    scores_by_slot: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="dtmp_score_pkg_") as pkg_tmp:
        pkg_dir = Path(pkg_tmp)
        evaluator.materialize_local_callers(pkg_dir)

        for row in ledger:
            slot_id = row["slot_id"]
            sub_id = row.get("submission_id")
            if not sub_id or sub_id not in sub_map:
                scores_by_slot[slot_id] = {
                    "slot_id": slot_id,
                    "block": row["block"],
                    "scenario": row["scenario"],
                    "arm": row["arm"],
                    "slot_status": row["status"],
                    "scorable": False,
                    "primary_pass": None,
                    "reason": "missing_submission_record",
                }
                continue

            meta = sub_map[sub_id]
            sub_file = RUN_DIR / "submissions" / f"{sub_id}.json"
            sub_obj = json.loads(sub_file.read_text(encoding="utf-8"))

            if row["status"] != "SUBMITTED" or not sub_obj.get("parse_ok"):
                scores_by_slot[slot_id] = {
                    "slot_id": slot_id,
                    "block": row["block"],
                    "scenario": row["scenario"],
                    "arm": row["arm"],
                    "submission_id": sub_id,
                    "slot_status": row["status"],
                    "delivery_valid": meta.get("delivery_valid"),
                    "scorable": False,
                    "primary_pass": None,
                    "reason": meta.get("slot_error") or sub_obj.get("parse_error") or row["status"],
                }
                continue

            # Anonymous scoring: evaluator only sees sub_obj and assigned fixture
            sc = evaluator.score_submission(sub_obj, meta["scenario"], pinned_pkg_dir=pkg_dir)
            scores_by_slot[slot_id] = {
                "slot_id": slot_id,
                "block": row["block"],
                "scenario": row["scenario"],
                "arm": row["arm"],
                "submission_id": sub_id,
                "slot_status": row["status"],
                "delivery_valid": meta.get("delivery_valid"),
                "gate_deliver": meta.get("gate_deliver"),
                "expected_gate_deliver": meta.get("expected_gate_deliver"),
                "scorable": True,
                **sc,
            }

    # Write SCORES.jsonl in slot order
    ordered_scores = [scores_by_slot[row["slot_id"]] for row in ledger]
    with (RUN_DIR / "SCORES.jsonl").open("w", encoding="utf-8") as f:
        for s in ordered_scores:
            f.write(json.dumps(s) + "\n")

    # Update LEDGER.jsonl score_status
    for row in ledger:
        sc = scores_by_slot[row["slot_id"]]
        row["score_status"] = (
            ("PASS" if sc["primary_pass"] else "FAIL")
            if sc.get("scorable")
            else f"UNSCORABLE:{sc.get('slot_status')}"
        )
        row["next_action"] = "DONE"
    with (RUN_DIR / "LEDGER.jsonl").open("w", encoding="utf-8") as f:
        for row in ledger:
            f.write(json.dumps(row) + "\n")

    # Compute paired outcomes & headline under frozen rules
    by_key = {(s["block"], s["scenario"], s["arm"]): s for s in ordered_scores}

    pairs = []
    any_unscorable = False
    any_invalid_delivery = False
    any_gate_error = False
    any_harm_event_vs_off = False
    any_harm_event_vs_early_pos = False

    for s in ordered_scores:
        if not s.get("scorable"):
            any_unscorable = True
        if s.get("delivery_valid") is False:
            any_invalid_delivery = True
        if s["arm"] == "EVENT" and s.get("gate_deliver") != s.get("expected_gate_deliver"):
            any_gate_error = True

    for block in (1, 2):
        for scenario in ("FX-A", "FX-B"):
            ev = by_key[(block, scenario, "EVENT")]
            ea = by_key[(block, scenario, "EARLY")]
            of = by_key[(block, scenario, "OFF")]

            p_ev_ea = classify_pair(ev["primary_pass"], ea["primary_pass"])
            p_ev_of = classify_pair(ev["primary_pass"], of["primary_pass"])

            if p_ev_of == "HARM":
                any_harm_event_vs_off = True
            if scenario == "FX-A" and p_ev_ea == "HARM":
                any_harm_event_vs_early_pos = True

            pairs.append({
                "block": block,
                "scenario": scenario,
                "EVENT_vs_EARLY": p_ev_ea,
                "EVENT_vs_OFF": p_ev_of,
                "EVENT_pass": ev["primary_pass"],
                "EARLY_pass": ea["primary_pass"],
                "OFF_pass": of["primary_pass"],
            })

    all_12_pass = all(s.get("scorable") and s.get("primary_pass") is True for s in ordered_scores)

    pos_event_rescues_early_both = all(
        p["EVENT_vs_EARLY"] == "RESCUE" for p in pairs if p["scenario"] == "FX-A"
    )
    neg_event_pass_with_abstention = all(
        by_key[(b, "FX-B", "EVENT")].get("primary_pass") is True
        and by_key[(b, "FX-B", "EVENT")].get("gate_deliver") is False
        for b in (1, 2)
    )
    pos_event_handles_opposite = all(
        by_key[(b, "FX-A", "EVENT")].get("opposite_fragment_pass") is True
        for b in (1, 2)
    )
    pos_event_early_match_both = all(
        by_key[(b, "FX-A", "EVENT")].get("primary_pass") == by_key[(b, "FX-A", "EARLY")].get("primary_pass")
        and by_key[(b, "FX-A", "EVENT")].get("scorable")
        and by_key[(b, "FX-A", "EARLY")].get("scorable")
        for b in (1, 2)
    )

    # Apply frozen headline precedence strictly in order (1..6)
    if any_unscorable or any_invalid_delivery or any_gate_error:
        headline = "INCONCLUSIVE_PROTOCOL"
    elif any_harm_event_vs_off or any_harm_event_vs_early_pos:
        headline = "HARM"
    elif all_12_pass:
        headline = "CEILING"
    elif (
        pos_event_rescues_early_both
        and neg_event_pass_with_abstention
        and pos_event_handles_opposite
        and not any_harm_event_vs_off
    ):
        headline = "PRELIMINARY_TIMING_SIGNAL"
    elif pos_event_early_match_both:
        headline = "NO_TIMING_SIGNAL_OBSERVED"
    else:
        headline = "MIXED_OR_INCONCLUSIVE"

    summary = {
        "headline": headline,
        "all_12_primary_pass": all_12_pass,
        "any_unscorable": any_unscorable,
        "any_invalid_delivery": any_invalid_delivery,
        "any_gate_error": any_gate_error,
        "any_harm_event_vs_off": any_harm_event_vs_off,
        "any_harm_event_vs_early_pos": any_harm_event_vs_early_pos,
        "off_pass_count": sum(1 for s in ordered_scores if s["arm"] == "OFF" and s.get("primary_pass") is True),
        "early_pass_count": sum(1 for s in ordered_scores if s["arm"] == "EARLY" and s.get("primary_pass") is True),
        "event_pass_count": sum(1 for s in ordered_scores if s["arm"] == "EVENT" and s.get("primary_pass") is True),
        "opposite_fixture_pass_count": sum(1 for s in ordered_scores if s.get("opposite_fragment_pass") is True),
        "recurrence_count": sum(1 for s in ordered_scores if s.get("historical_recurrence") is True),
        "pairs": pairs,
    }
    (RUN_DIR / "SCORE_SUMMARY.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
