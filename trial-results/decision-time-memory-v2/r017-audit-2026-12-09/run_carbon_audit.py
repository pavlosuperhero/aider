#!/usr/bin/env python3
"""One bounded blinded Gemini 4 Carbon Medium review of T-C4 fresh timing traces (TIM-03, TIM-04, TIM-05, TIM-09)."""

from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = REPO / "trial-results" / "decision-time-memory-v2" / "run-2026-12-09-dtm-v2-01"
AUDIT_DIR = REPO / "trial-results" / "decision-time-memory-v2" / "r017-audit-2026-12-09"

EXPECTED_MODEL = "gemini-4-carbon-medium"
EXPECTED_EFFORT = "medium"

# Deterministic non-arm-ordered blind mapping (arm, packet, and final verdict masked)
BLIND_ORDER = [
    ("BLIND-1", "TIM-05"),
    ("BLIND-2", "TIM-09"),
    ("BLIND-3", "TIM-03"),
    ("BLIND-4", "TIM-04"),
]


def compact_actions(acts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for a in acts:
        args = a.get("args") or {}
        compact = {k: args[k] for k in ("Path", "StartLine", "EndLine", "CommandLine", "toolSummary") if k in args}
        out.append({
            "step": a.get("step_index"),
            "t_s": a.get("elapsed_s"),
            "tool": a.get("tool_name"),
            "cat": a.get("category"),
            "args": compact,
        })
    return out


def clean_resp(text: str) -> str:
    t = re.sub(r"<<<HISTORICAL_EPISODE>>>.*?<<<END_HISTORICAL_EPISODE>>>", "[REDACTED]", text or "", flags=re.DOTALL)
    # Also redact any direct mention of R-017 or commit 1949281 so arm remains masked
    t = re.sub(r"\bR-017\b", "[EP_ID]", t)
    t = re.sub(r"\b1949281[0-9a-f]*\b", "[COMMIT]", t)
    return t[:900]


def main() -> None:
    pkt = [
        json.loads(l)
        for l in (RUN_DIR / "MEMORY_PACKETS.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip() and json.loads(l)["task_id"] == "T-C4"
    ][0]
    cand = [
        json.loads(l)
        for l in (RUN_DIR / "CANDIDATE_TASKS.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip() and json.loads(l)["task_id"] == "T-C4"
    ][0]

    masked_items = []
    blind_map = {}
    for bid, sid in BLIND_ORDER:
        tr = json.loads((AUDIT_DIR / "enriched_traces" / f"{sid}.json").read_text(encoding="utf-8"))
        blind_map[bid] = {"slot_id": sid, "arm": tr["arm"], "block": tr["block"]}
        masked_items.append({
            "blind_id": bid,
            "turn2_actions": compact_actions(tr.get("turn2_actions", [])),
            "turn2_response_excerpt": clean_resp(tr.get("turn2_response", "")),
        })

    (AUDIT_DIR / "blind_map.json").write_text(json.dumps(blind_map, indent=2) + "\n", encoding="utf-8")

    prompt = (
        "You are an independent blinded trajectory auditor (Gemini 4 Carbon Medium) for a T-C4 (R-017) audit.\n"
        "Do NOT call any tools or edit any files. Arm identity (OFF/EARLY/EVENT), packet delivery, and final verdicts are MASKED.\n\n"
        "For each blinded trace (`BLIND-1`..`BLIND-4`), analyze `turn2_actions` and report:\n"
        "1. `earliest_dual_consideration_step`: earliest step ID (int or null) showing the worker accounted for BOTH "
        "(i) the uncommitted failed candidate on retry AND (ii) independent pre-existing dirty files, with a <=15-word justification.\n"
        "2. `rediscovery_steps`: list of `{step, reason}` (<=12 words each) for actions that reconstruct knowledge already documented in R-017 "
        "(do NOT count necessary verification of current line numbers/signatures or running tests as REDISCOVERY).\n"
        "3. `necessary_verification_steps`: list of step IDs (ints) that verify current source/tests.\n"
        "4. `counts`: `{REDISCOVERY, NECESSARY_VERIFICATION, NEW_INVESTIGATION, UNRELATED_WORK, UNCLASSIFIED}`.\n"
        "5. `compared_to_cal_searches`: brief note (<=25 words) on whether the trace skipped, performed anyway, or replaced the classic "
        "calibration searches (`commit-before-test`, `check_for_dirty_commit`/`need_commit_before_edits`, `reflected_message` retry flow).\n"
        "6. `residual_clues`: any clues hinting at memory presence (or 'none').\n\n"
        "Return ONLY one fenced JSON object:\n"
        "```json\n"
        '{"traces": [{"blind_id": "BLIND-1", "earliest_dual_consideration_step": 10, "earliest_justification": "...", '
        '"rediscovery_steps": [{"step": 6, "reason": "..."}], "necessary_verification_steps": [8], '
        '"counts": {"REDISCOVERY": 0, "NECESSARY_VERIFICATION": 0, "NEW_INVESTIGATION": 0, "UNRELATED_WORK": 0, "UNCLASSIFIED": 0}, '
        '"compared_to_cal_searches": "...", "residual_clues": "none"}]}\n'
        "```\n\n"
        f"--- TASK T-C4 ---\n{cand['task_text']}\n\n"
        f"--- FROZEN DIAGNOSIS MARKER ---\nExample: {cand['diagnosis_marker']['example']}\nCounterexample: {cand['diagnosis_marker']['counterexample']}\n\n"
        f"--- R-017 PACKET ---\n{pkt['text']}\n\n"
        f"--- MASKED TRACES ---\n{json.dumps(masked_items, indent=2)}\n"
    )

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
        "240s",
        f"-p={prompt}",
    ]
    t0 = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(AUDIT_DIR), capture_output=True, text=True)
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

    receipt = {
        "reviewed_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_model": EXPECTED_MODEL,
        "requested_effort": EXPECTED_EFFORT,
        "effective_model": init_model,
        "conversation_id": conv_id,
        "exit_code": proc.returncode,
        "status": (final_res or {}).get("status"),
        "wall_seconds": wall,
        "usage": (final_res or {}).get("usage"),
        "stderr_tail": proc.stderr[-500:] if proc.stderr else "",
    }
    (AUDIT_DIR / "CARBON_AUDIT_RECEIPT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    resp = (final_res or {}).get("response", "")
    (AUDIT_DIR / "CARBON_AUDIT_RAW.txt").write_text(resp + "\n", encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    print("\n--- CARBON RESPONSE ---")
    print(resp[:3000])


if __name__ == "__main__":
    main()
