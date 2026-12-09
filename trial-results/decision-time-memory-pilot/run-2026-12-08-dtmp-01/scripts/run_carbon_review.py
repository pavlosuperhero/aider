#!/usr/bin/env python3
"""Run independent Carbon Medium pre-dispatch review of the frozen pilot artifacts."""

from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = REPO / "trial-results" / "decision-time-memory-pilot" / "run-2026-12-08-dtmp-01"
PRIVATE_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/cfd6a538-08ea-4fef-8c02-b69112d4943e/scratch/dtmp_private")

EXPECTED_MODEL = "gemini-4-carbon-medium"
EXPECTED_EFFORT = "medium"


def main() -> None:
    protocol = (RUN_DIR / "PROTOCOL.md").read_text(encoding="utf-8")
    r019 = json.loads((RUN_DIR / "R019_PACKET.json").read_text(encoding="utf-8"))
    prompts = json.loads((RUN_DIR / "FROZEN_PROMPTS.json").read_text(encoding="utf-8"))
    gate_spec = json.loads((RUN_DIR / "GATE_SPEC.json").read_text(encoding="utf-8"))
    eval_val = json.loads((PRIVATE_DIR / "evaluator_validation.json").read_text(encoding="utf-8"))

    review_prompt = (
        "You are an independent pre-dispatch reviewer (Gemini 4 Carbon Medium) for a controlled 12-slot decision-time memory pilot.\n"
        "Do NOT call any tools or edit any files. Everything you need is provided inline below.\n\n"
        "Please audit the frozen pre-dispatch package and return a concise structured Markdown review covering:\n"
        "1. **Worker-Visible Rendering Check**: Inspect Turn 1 (OFF/EARLY/EVENT) and Turn 2 (FX-A/FX-B with/without packet). Verify: (a) no precomputed `status` answer is leaked in the discovery observations, (b) no arm names, gate verdicts, urgency cues, expected verdicts, suggestive fixture names, or study instructions leak to the worker, (c) delimiters and packet bytes are identical across EARLY and EVENT actual deliveries, and (d) Turn 1 genuine source inspection prevents premature decision/code.\n"
        "2. **Gate Input & Policy Check**: Verify `should_deliver_r019` inputs, fail-closed behavior, expected delivery on FX-A (True) vs FX-B (False), and whether mechanism attribution (`fixture_backed_deterministic_predicate`) is honest.\n"
        "3. **R-019 Directness Assessment**: Explicitly record how directly the verbatim R-019 text states the answer (including status names already present: `NO_EVIDENCE`, `incomplete`), and what scope of claim a result on this near-verbatim rule supports.\n"
        "4. **Representativeness & Evaluator Check**: Verify whether the decision slice preserves the CAL-T1-02 empty-pool short-circuit opportunity and whether the 4 validation cases (`evaluator_validation.json`) adequately verify the dual-interface evaluator.\n"
        "5. **Verdict**: State clearly `APPROVE_FOR_DISPATCH`, `REVISE_BEFORE_DISPATCH` (list exact blocking defects), or `BLOCKED`.\n\n"
        "--- PROTOCOL.md ---\n"
        f"{protocol}\n\n"
        "--- R019_PACKET.json ---\n"
        f"{json.dumps(r019, indent=2)}\n\n"
        "--- RENDERED WORKER PROMPTS ---\n"
        f"### Turn 1 (OFF / EVENT):\n{prompts['rendered']['turn1']['OFF']}\n\n"
        f"### Turn 1 (EARLY):\n{prompts['rendered']['turn1']['EARLY']}\n\n"
        f"### Turn 2 (FX-A with packet):\n{prompts['rendered']['turn2']['FX-A_with_packet']}\n\n"
        f"### Turn 2 (FX-B no packet):\n{prompts['rendered']['turn2']['FX-B_no_packet']}\n\n"
        "--- GATE_SPEC.json ---\n"
        f"{json.dumps(gate_spec, indent=2)}\n\n"
        "--- EVALUATOR VALIDATION SUMMARY ---\n"
        f"{json.dumps(eval_val, indent=2)}\n"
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
        "180s",
        f"-p={review_prompt}",
    ]

    t0 = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(RUN_DIR), capture_output=True, text=True)
    wall = round(time.monotonic() - t0, 2)

    init_model = None
    conv_id = None
    final_res = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("event") == "init":
            init_model = (ev.get("init") or {}).get("model")
            conv_id = ev.get("conversation_id")
        elif ev.get("event") == "result":
            final_res = ev.get("result")

    response_text = (final_res or {}).get("response", "")
    (RUN_DIR / "REVIEW.md").write_text(response_text + "\n", encoding="utf-8")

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
    (RUN_DIR / "CARBON_REVIEW_RECEIPT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    print("\n--- REVIEW EXCERPT ---")
    print(response_text[:2500])


if __name__ == "__main__":
    main()
