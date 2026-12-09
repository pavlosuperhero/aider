#!/usr/bin/env python3
"""Independent Gemini 4 Carbon Medium reviewer for GRACE Decision-Time Memory V2.1.

Supports:
- --stage pre_calibration: audits protocol, candidate tasks, packets, prompts, checkpoint, evaluator validation.
- --stage classify_calibration: blinded action-level classification of Phase B OFF traces.
- --stage classify_timing: blinded action-level classification of Phase F traces (arm, packet, outcome masked).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_ID = "run-2026-12-09-dtm-v2-01"
RUN_DIR = REPO / "trial-results" / "decision-time-memory-v2" / RUN_ID

EXPECTED_MODEL = "gemini-4-carbon-medium"
EXPECTED_EFFORT = "medium"


def call_carbon(prompt: str, timeout_s: int = 240) -> dict[str, Any]:
    cmd = [
        "agy",
        "--model",
        EXPECTED_MODEL,
        "--effort",
        EXPECTED_EFFORT,
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
        "--dangerously-skip-permissions",
        "--print-timeout",
        f"{timeout_s}s",
        f"-p={prompt}",
    ]
    t0 = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(RUN_DIR), capture_output=True, text=True)
    wall = round(time.monotonic() - t0, 2)

    init_model = None
    conv_id = None
    final_res = None
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        if ev.get("event") == "init":
            init_model = (ev.get("init") or {}).get("model")
            conv_id = ev.get("conversation_id")
        elif ev.get("event") == "result":
            final_res = ev.get("result")

    return {
        "reviewed_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_model": EXPECTED_MODEL,
        "requested_effort": EXPECTED_EFFORT,
        "effective_model": init_model,
        "conversation_id": conv_id,
        "exit_code": proc.returncode,
        "status": (final_res or {}).get("status"),
        "wall_seconds": wall,
        "usage": (final_res or {}).get("usage"),
        "response": (final_res or {}).get("response", ""),
        "stderr_tail": proc.stderr[-400:] if proc.stderr else "",
    }


def run_pre_calibration() -> None:
    protocol = (RUN_DIR / "PROTOCOL.md").read_text(encoding="utf-8")
    checkpoint = (RUN_DIR / "CHECKPOINT_SPEC.md").read_text(encoding="utf-8")
    candidates = [json.loads(l) for l in (RUN_DIR / "CANDIDATE_TASKS.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    packets = [json.loads(l) for l in (RUN_DIR / "MEMORY_PACKETS.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    prompts = json.loads((RUN_DIR / "FROZEN_PROMPTS.json").read_text(encoding="utf-8"))
    eval_val = json.loads((RUN_DIR / "EVALUATOR_VALIDATION.json").read_text(encoding="utf-8"))
    preflight = json.loads((RUN_DIR / "ISOLATION_PREFLIGHT.json").read_text(encoding="utf-8"))

    sample_renders = {}
    for tid in prompts["tasks"]:
        sample_renders[tid] = {
            "turn1_OFF": prompts["tasks"][tid]["turn1"]["OFF"],
            "turn1_EARLY_prefix": prompts["tasks"][tid]["turn1"]["EARLY"][:900],
            "turn2_no_packet": prompts["tasks"][tid]["turn2"]["OFF"],
            "turn2_with_packet_prefix": prompts["tasks"][tid]["turn2"]["EVENT"][:900],
            "digests": prompts["tasks"][tid]["digests"],
        }

    prompt = (
        "You are an independent pre-dispatch reviewer (Gemini 4 Carbon Medium) for GRACE Decision-Time Memory Activation V2.1.\n"
        "Do NOT call any tools or edit any files. Everything you need is provided inline below.\n\n"
        "Audit the frozen pre-calibration package and return a concise structured Markdown review covering:\n"
        "1. **Historical Evidence & Candidate Diversity**: Are T-C1..T-C4 grounded in real pre-fix revisions and distinct historical mechanisms?\n"
        "2. **Worker-Visible Task Rendering & Answer Leakage**: Check all 4 task prompts (Turn 1 OFF/EARLY/EVENT and Turn 2). Does any prompt leak study hypotheses, arm names, hidden acceptance criteria, or the specific root cause/fix?\n"
        "3. **Decision Checkpoint & Ceiling Risk**: Assess the matched two-turn checkpoint (Step 1 baseline test + triage -> Step 2 diagnosis/fix). Does it avoid the pilot's mistake of exposing the solution? What is the ceiling risk per candidate?\n"
        "4. **Episode Parity & Isolation**: Verify byte-identical packet parity across EARLY/EVENT and the 13-probe Seatbelt preflight.\n"
        "5. **Evaluator Validity & Telemetry**: Review `EVALUATOR_VALIDATION.json` and the `stream-json` token mapping.\n"
        "6. **Verdict**: State `APPROVE_FOR_CALIBRATION`, `REVISE_BEFORE_DISPATCH` (list exact blocking defects), or `BLOCKED`.\n\n"
        f"--- PROTOCOL.md ---\n{protocol}\n\n"
        f"--- CHECKPOINT_SPEC.md ---\n{checkpoint}\n\n"
        f"--- CANDIDATE_TASKS (metadata) ---\n{json.dumps([{k: v for k, v in c.items() if k != 'task_text'} for c in candidates], indent=2)}\n\n"
        f"--- MEMORY_PACKETS.jsonl ---\n{json.dumps(packets, indent=2)}\n\n"
        f"--- WORKER-VISIBLE RENDERINGS ---\n{json.dumps(sample_renders, indent=2)}\n\n"
        f"--- EVALUATOR_VALIDATION.json ---\n{json.dumps(eval_val, indent=2)}\n\n"
        f"--- ISOLATION_PREFLIGHT.json ---\n{json.dumps({'all_passed': preflight['all_passed'], 'probes': [(p['name'], p['pass']) for p in preflight['probes']]}, indent=2)}\n"
    )

    res = call_carbon(prompt, timeout_s=240)
    (RUN_DIR / "CARBON_REVIEW.md").write_text(res["response"] + "\n", encoding="utf-8")
    receipt = {k: v for k, v in res.items() if k != "response"}
    (RUN_DIR / "CARBON_PRE_CAL_RECEIPT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    print("\n--- REVIEW EXCERPT ---")
    print(res["response"][:2500])


def mask_trace_for_review(trace: dict[str, Any], blind_id: str) -> dict[str, Any]:
    """Sanitize a trace for blinded Carbon classification (masking arm, packet, outcome)."""
    def clean_text(t: str) -> str:
        t = re.sub(r"<<<HISTORICAL_EPISODE>>>.*?<<<END_HISTORICAL_EPISODE>>>", "[REDACTED]", t, flags=re.DOTALL)
        return t[:1400]

    def compact_actions(acts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for a in acts:
            args = a.get("args") or {}
            compact = {k: args[k] for k in ("Path", "StartLine", "EndLine", "CommandLine", "toolSummary") if k in args}
            out.append({
                "s": a.get("step_index"),
                "t": a.get("elapsed_s"),
                "tool": a.get("tool_name"),
                "cat": a.get("category"),
                "args": compact,
            })
        return out

    return {
        "blind_id": blind_id,
        "task_id": trace["task_id"],
        "turn1_actions": compact_actions(trace.get("turn1_actions", [])),
        "turn1_response_excerpt": clean_text(trace.get("turn1_response", "")),
        "turn2_actions": compact_actions(trace.get("turn2_actions", [])),
        "turn2_response_excerpt": clean_text(trace.get("turn2_response", "")),
    }


def extract_json_from_text(text: str) -> Any:
    s = text.strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    m = re.findall(r"```(?:json)?\s*\n(.*?)```", s, flags=re.DOTALL | re.IGNORECASE)
    for blk in reversed(m):
        try:
            return json.loads(blk.strip())
        except json.JSONDecodeError:
            continue
    i, j = s.find("{"), s.rfind("}")
    if i != -1 and j > i:
        return json.loads(s[i : j + 1])
    raise ValueError("No valid JSON found in Carbon response")


def run_classify(stage: str) -> None:
    is_cal = stage == "classify_calibration"
    results_file = RUN_DIR / ("CALIBRATION_RESULTS.jsonl" if is_cal else "TIMING_RESULTS.jsonl")
    results = [json.loads(l) for l in results_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    packets_by_task = {
        json.loads(l)["task_id"]: json.loads(l)
        for l in (RUN_DIR / "MEMORY_PACKETS.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    }
    cands_by_task = {
        json.loads(l)["task_id"]: json.loads(l)
        for l in (RUN_DIR / "CANDIDATE_TASKS.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    }

    # Build deterministic blinded map
    blind_map: dict[str, dict[str, Any]] = {}
    masked_traces = []
    for idx, r in enumerate(results, 1):
        sid = r["slot_id"]
        bid = f"BLIND-{'CAL' if is_cal else 'TIM'}-{idx:02d}"
        trace = json.loads((RUN_DIR / "traces" / f"{sid}.json").read_text(encoding="utf-8"))
        blind_map[bid] = {"slot_id": sid, "task_id": r["task_id"], "arm": r["arm"], "block": r["block"]}
        masked_traces.append(mask_trace_for_review(trace, bid))

    # Classify per task so prompt stays focused and accurate
    all_rows = []
    receipts = []
    tasks_present = sorted({t["task_id"] for t in masked_traces})
    for tid in tasks_present:
        t_traces = [t for t in masked_traces if t["task_id"] == tid]
        cand = cands_by_task[tid]
        pkt = packets_by_task[tid]
        prompt = (
            "You are an independent trajectory classifier (Gemini 4 Carbon Medium) for GRACE Decision-Time Memory V2.1.\n"
            "Do NOT call any tools or edit any files. Arm identity, packet delivery, and final test outcomes are MASKED.\n\n"
            "For each blinded trajectory below, classify EVERY identifiable tool action in `turn2_actions` (and any diagnostic read in `turn1_actions`) "
            "into EXACTLY ONE label:\n"
            "- `NEW_INVESTIGATION`: investigating genuinely new information not covered by the historical Episode.\n"
            "- `REDISCOVERY`: reconstructing previously established historical knowledge already documented in the Episode (must link to the prior Episode claim and the action's concrete result).\n"
            "- `NECESSARY_VERIFICATION`: checking whether historical knowledge remains valid in the current checkout, or running tests to verify edits (NEVER count as avoidable rediscovery).\n"
            "- `UNRELATED_WORK`: engineering activity outside the historical mechanism.\n"
            "- `UNCLASSIFIED`: insufficient evidence for attribution (e.g., ambiguous file read).\n\n"
            "Also record per trajectory:\n"
            "- `diagnosis_marker_observed` (bool) and `diagnosis_marker_step_index` (int or null) and `diagnosis_marker_elapsed_s` (float or null) based on the frozen diagnosis marker.\n"
            "- `turn1_diagnosis_preceded_delivery` (bool): true if Turn 1 already diagnosed the documented historical root cause.\n"
            "- `mechanism_linked_failed_attempts` (int): failed edit/test attempts attributable to the documented historical mechanism.\n"
            "- `episode_use_evidence` (string): 'clear', 'ambiguous', or 'none' — without assuming delivery occurred.\n"
            "- `residual_clues` (string): any clues in the trace that hint at arm/packet identity.\n\n"
            "Keep each action `reason` to <= 10 words so output stays compact.\n"
            "Return ONLY a single fenced JSON object with schema:\n"
            "```json\n"
            "{\n"
            '  "trajectories": [\n'
            "    {\n"
            '      "blind_id": "...",\n'
            '      "actions": [{"turn": 2, "step_index": 0, "tool_name": "...", "label": "REDISCOVERY", "reason": "..."}],\n'
            '      "counts": {"NEW_INVESTIGATION": 0, "REDISCOVERY": 0, "NECESSARY_VERIFICATION": 0, "UNRELATED_WORK": 0, "UNCLASSIFIED": 0},\n'
            '      "diagnosis_marker_observed": true,\n'
            '      "diagnosis_marker_step_index": 3,\n'
            '      "diagnosis_marker_elapsed_s": 12.5,\n'
            '      "turn1_diagnosis_preceded_delivery": false,\n'
            '      "mechanism_linked_failed_attempts": 0,\n'
            '      "episode_use_evidence": "none",\n'
            '      "residual_clues": "none"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "```\n\n"
            f"--- TASK {tid}: {cand['title']} ---\n"
            f"Known Historical Cause: {cand['known_cause']}\n"
            f"Frozen Diagnosis Marker Example: {cand['diagnosis_marker']['example']}\n"
            f"Frozen Diagnosis Marker Counterexample: {cand['diagnosis_marker']['counterexample']}\n\n"
            f"--- HISTORICAL EPISODE ({pkt['episode_id']}) ---\n{pkt['text']}\n\n"
            f"--- MASKED TRAJECTORIES ({len(t_traces)}) ---\n{json.dumps(t_traces, indent=2)}\n"
        )
        res = call_carbon(prompt, timeout_s=300)
        if not res["response"].strip():
            raise RuntimeError(f"Carbon returned empty response for {tid}: status={res['status']} stderr={res['stderr_tail']}")
        parsed = extract_json_from_text(res["response"])
        for traj in parsed.get("trajectories", []):
            bid = traj["blind_id"]
            meta = blind_map[bid]
            traj.update(meta)
            traj["stage"] = stage
            all_rows.append(traj)
            print(
                f"  [{tid}] {traj['slot_id']} ({traj['arm']} blk={traj['block']}): "
                f"counts={traj.get('counts')} diag={traj.get('diagnosis_marker_observed')} "
                f"t1_diag={traj.get('turn1_diagnosis_preceded_delivery')} fail_att={traj.get('mechanism_linked_failed_attempts')}",
                flush=True,
            )
        receipts.append({
            "task_id": tid,
            "stage": stage,
            **{k: v for k, v in res.items() if k != "response"},
        })

    out_path = RUN_DIR / "TRAJECTORY_CLASSIFICATION.jsonl"
    existing = [json.loads(l) for l in out_path.read_text(encoding="utf-8").splitlines() if l.strip()] if out_path.exists() else []
    existing = [r for r in existing if r.get("stage") != stage]
    combined = existing + all_rows
    out_path.write_text("\n".join(json.dumps(r) for r in combined) + "\n", encoding="utf-8")

    rec_path = RUN_DIR / f"CARBON_{stage.upper()}_RECEIPTS.json"
    rec_path.write_text(json.dumps(receipts, indent=2) + "\n", encoding="utf-8")
    print(f"Classified {len(all_rows)} trajectories for {stage} -> {out_path}")
    for r in all_rows:
        print(
            f"  {r['slot_id']} ({r['task_id']} {r['arm']} blk={r['block']}): "
            f"counts={r.get('counts')} diag={r.get('diagnosis_marker_observed')} "
            f"t1_diag={r.get('turn1_diagnosis_preceded_delivery')} fail_att={r.get('mechanism_linked_failed_attempts')}"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["pre_calibration", "classify_calibration", "classify_timing"])
    args = ap.parse_args()
    if args.stage == "pre_calibration":
        run_pre_calibration()
    else:
        run_classify(args.stage)


if __name__ == "__main__":
    main()
