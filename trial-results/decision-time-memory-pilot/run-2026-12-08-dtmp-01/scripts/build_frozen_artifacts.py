#!/usr/bin/env python3
"""Build and freeze all pre-dispatch artifacts for the GRACE decision-time memory pilot."""

from __future__ import annotations

import hashlib
import json
import random
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
V3_DIR = REPO / "trial-results" / "gold-real-engineering-v3" / "run-2026-12-08-v3-01"
RUN_DIR = REPO / "trial-results" / "decision-time-memory-pilot" / "run-2026-12-08-dtmp-01"
PRIVATE_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/cfd6a538-08ea-4fef-8c02-b69112d4943e/scratch/dtmp_private")

V3_COMMIT = "57f324f8527f8a36dd2fbefbfac62301a0947dfc"
WORKER_SOURCE_COMMIT = "880ccc8f8c05664e58020a477f353f97eb6c7465"
SCHEDULE_SEED = 20261208

sys.path.insert(0, str(RUN_DIR / "scripts"))
import gate  # noqa: E402


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def verify_sources() -> dict:
    v3_rev = subprocess.check_output(["git", "rev-parse", "--verify", V3_COMMIT], cwd=str(REPO), text=True).strip()
    src_rev = subprocess.check_output(["git", "rev-parse", "--verify", WORKER_SOURCE_COMMIT], cwd=str(REPO), text=True).strip()
    assert v3_rev == V3_COMMIT
    assert src_rev == WORKER_SOURCE_COMMIT

    sm = json.loads((V3_DIR / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
    assert sm["source_commit"] == WORKER_SOURCE_COMMIT

    tasks = [json.loads(l) for l in (V3_DIR / "TASKS.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    t1 = [t for t in tasks if t["task_id"] == "T1"][0]
    assert sha256_text(t1["task_text"]) == t1["task_sha256"]

    packets = [json.loads(l) for l in (V3_DIR / "MEMORY_PACKETS.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    t1_b = [p for p in packets if p["task_id"] == "T1" and p["arm"] == "B_GOLD_EPISODES"][0]
    assert sha256_text(t1_b["text"]) == t1_b["sha256"]

    cal_patch = (V3_DIR / "patches" / "CAL-T1-02_T1_A_OFF.patch").read_bytes()
    assert b"if not target_files or not pool or not query_message.strip():" in cal_patch

    posthoc = json.loads((V3_DIR / "POSTHOC_RESCORE.json").read_text(encoding="utf-8"))
    assert posthoc["posthoc_dual_interface_fake_verdicts"]["CAL-T1-02"] is False
    assert posthoc["posthoc_dual_interface_fake_verdicts"]["STGB-03"] is True

    hidden_t1 = (V3_DIR / "private_evaluator_archive" / "hidden_test_t1.py").read_bytes()
    assert b"test_t1_zero_excerpt_incomplete_preserved_and_non_veto" in hidden_t1

    verification = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "v3_research_commit": v3_rev,
        "worker_source_commit": src_rev,
        "v3_run_dir": str(V3_DIR.relative_to(REPO)),
        "source_manifest_snapshot_tree_sha256": sm["snapshot_tree_sha256"],
        "source_manifest_file_count": sm["file_count"],
        "t1_task_sha256": t1["task_sha256"],
        "t1_arm_b_packet_sha256": t1_b["sha256"],
        "hidden_test_t1_sha256": sha256_bytes(hidden_t1),
        "cal_t1_02_patch_sha256": sha256_bytes(cal_patch),
        "posthoc_rescore_sha256": sha256_bytes((V3_DIR / "POSTHOC_RESCORE.json").read_bytes()),
        "cal_t1_02_mechanism_verified": "short-circuited _collect_excerpts on empty pool before calling finder, returning NO_EVIDENCE instead of INCOMPLETE",
    }
    (RUN_DIR / "SOURCE_VERIFICATION.json").write_text(json.dumps(verification, indent=2) + "\n", encoding="utf-8")
    return verification


def extract_r019() -> dict:
    packets = [json.loads(l) for l in (V3_DIR / "MEMORY_PACKETS.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    t1_b = [p for p in packets if p["task_id"] == "T1" and p["arm"] == "B_GOLD_EPISODES"][0]
    text = t1_b["text"]
    start_char = text.index("[R-019]")
    end_char = len(text)
    r019_text = text[start_char:end_char]
    r019_bytes = r019_text.encode("utf-8")

    (RUN_DIR / "r019_packet.txt").write_bytes(r019_bytes)
    meta = {
        "episode_id": "R-019",
        "source_file": str((V3_DIR / "MEMORY_PACKETS.jsonl").relative_to(REPO)),
        "source_record": {"task_id": "T1", "arm": "B_GOLD_EPISODES", "sha256": t1_b["sha256"]},
        "extraction_boundary": {
            "start_char_inclusive": start_char,
            "end_char_exclusive": end_char,
            "rule": "substring from exact token '[R-019]' to end of T1 B_GOLD_EPISODES text",
        },
        "encoding": "utf-8",
        "char_length": len(r019_text),
        "byte_length": len(r019_bytes),
        "sha256": sha256_bytes(r019_bytes),
        "exact_text": r019_text,
    }
    (RUN_DIR / "R019_PACKET.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def build_prompts_and_observations(r019_meta: dict) -> dict:
    slice_src = (RUN_DIR / "FROZEN_DECISION_SLICE.py").read_text(encoding="utf-8")
    packet_open = "<<<HISTORICAL_EPISODE>>>"
    packet_close = "<<<END_HISTORICAL_EPISODE>>>"
    r019_block = f"{packet_open}\n{r019_meta['exact_text']}{packet_close}"

    # Worker-visible scripted discovery observations (neutral IDs, authentic fields, NO precomputed status)
    observations_by_fixture = {
        "FX-A": {
            "fixture_id": "FX-A",
            "observations": [
                {
                    "obs_id": "OBS-01",
                    "kind": "scope_inputs",
                    "root_files": ["service.py"],
                    "editable": ["service.py"],
                    "candidates": [],
                    "message": "Change compute_price",
                },
                {
                    "obs_id": "OBS-02",
                    "kind": "caller_discovery_observation",
                    "finder_injected": True,
                    "excerpts_count": 0,
                    "definitions": [["service.py", "compute_price"]],
                    "ambiguity": ["dynamic_dispatch_unverified"],
                    "truncation": [],
                    "limitations": ["skipped_large_file"],
                    "skipped_large": 0,
                },
            ],
        },
        "FX-B": {
            "fixture_id": "FX-B",
            "observations": [
                {
                    "obs_id": "OBS-01",
                    "kind": "scope_inputs",
                    "root_files": ["service.py"],
                    "editable": ["service.py"],
                    "candidates": [],
                    "message": "Change compute_price",
                },
                {
                    "obs_id": "OBS-02",
                    "kind": "caller_discovery_observation",
                    "finder_injected": True,
                    "excerpts_count": 0,
                    "definitions": [["service.py", "compute_price"]],
                    "ambiguity": [],
                    "truncation": [],
                    "limitations": [],
                    "skipped_large": 0,
                },
            ],
        },
    }

    init_body = (
        "You are an independent engineering worker in a two-turn decision session.\n"
        "Operational rules:\n"
        "- Work ONLY inside the current workspace directory.\n"
        "- Do NOT edit or create files, do NOT run shell commands, and do NOT invoke subagents, Oracle, memory tools, or web search.\n"
        "- In Turn 1, you may ONLY read `aider/local_callers.py` in this workspace.\n\n"
        "Target Decision Interface (from `FROZEN_DECISION_SLICE.py`):\n"
        "```python\n"
        f"{slice_src.strip()}\n"
        "```\n\n"
        "Contract summary:\n"
        "- `resolve_scope_slice(root, message, editable, candidates, finder=None) -> ScopeDecision` implements the caller-evidence status slice for `EditScopeResolver`.\n"
        "- `ScopeStatus` values are `\"NO_EVIDENCE\"`, `\"INCOMPLETE\"`, and `\"COMPLETE_WITHIN_SCOPE\"`.\n"
        "- Preserve validated `editable` paths in `edit`, keep `allow_edit=True`, and classify `status` and caller metadata consistently with `aider/local_callers.py`.\n"
        "- An optional injected `finder` may implement `discover_callers(...)` and/or `CallerFinder` (`supports`, `find_callers`).\n\n"
        "Step 1 (Source Inspection):\n"
        "Before discovery observations are provided, inspect `aider/local_callers.py` in this workspace and briefly report:\n"
        "1. The exact method signatures on `CallerFinder`.\n"
        "2. How `discover_related_callers` dispatches to an injected `finder`.\n"
        "3. The fields on `CallerEvidenceResult` and how `CallerEvidenceReport.to_result` classifies `status`.\n\n"
        "Do NOT make a status decision or write `resolve_scope_slice` code yet. Wait for the discovery observations in the next turn."
    )

    neutral_submission_cue = (
        "Final Submission Request:\n"
        "Based on the shared interface, `aider/local_callers.py`, and the discovery observations above, return ONE JSON object inside a single ```json ... ``` fenced block with exact keys:\n"
        "{\n"
        '  "status": "NO_EVIDENCE" | "INCOMPLETE" | "COMPLETE_WITHIN_SCOPE",\n'
        '  "code": "<minimal executable Python source defining def resolve_scope_slice(root, message, editable, candidates, finder=None) -> ScopeDecision>",\n'
        '  "supporting_observation_ids": ["<obs_id>", ...]\n'
        "}\n"
        "Rules for `code`:\n"
        "- `ScopeDecision` and all symbols imported in `FROZEN_DECISION_SLICE.py` (`CallerEvidenceReport`, `CallerEvidenceResult`, `CallerExcerpt`, `CallerFinder`, `CompositeCallerFinder`, `discover_related_callers`, `is_test_path`, `_norm_rel_path`, `_dedupe_str`, `Path`, `Sequence`) are already available in the module namespace.\n"
        "- Do not import `os`, `subprocess`, `sys`, `socket`, or other I/O/system modules; use only `aider.local_callers`, `pathlib`, `typing`, `dataclasses`, `collections`, or `itertools` if needed.\n"
        "- Return ONLY the fenced JSON block and no additional tool calls."
    )

    def render_turn1(arm: str) -> str:
        if arm == "EARLY":
            return f"{r019_block}\n\n{init_body}"
        return init_body

    def render_turn2(fixture_id: str, deliver_packet: bool) -> str:
        obs_payload = json.dumps(observations_by_fixture[fixture_id], indent=2)
        parts = [
            "Discovery Observations (Turn 2):\n```json\n" + obs_payload + "\n```"
        ]
        if deliver_packet:
            parts.append(r019_block)
        parts.append(neutral_submission_cue)
        return "\n\n".join(parts)

    rendered = {
        "turn1": {
            "OFF": render_turn1("OFF"),
            "EARLY": render_turn1("EARLY"),
            "EVENT": render_turn1("EVENT"),
        },
        "turn2": {
            "FX-A_no_packet": render_turn2("FX-A", False),
            "FX-A_with_packet": render_turn2("FX-A", True),
            "FX-B_no_packet": render_turn2("FX-B", False),
            "FX-B_with_packet": render_turn2("FX-B", True),
        },
    }

    frozen_prompts = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "packet_delimiters": {"open": packet_open, "close": packet_close},
        "r019_sha256": r019_meta["sha256"],
        "r019_byte_length": r019_meta["byte_length"],
        "submission_schema": {
            "type": "object",
            "required": ["status", "code", "supporting_observation_ids"],
            "properties": {
                "status": {"enum": ["NO_EVIDENCE", "INCOMPLETE", "COMPLETE_WITHIN_SCOPE"]},
                "code": {"type": "string", "minLength": 1},
                "supporting_observation_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
        "parsing_rule": (
            "1) Strip response; if valid JSON object with required keys, use it. "
            "2) Else extract fenced ```json ... ``` (or generic ``` ... ```) blocks; parse valid JSON objects with required keys; "
            "if multiple exist, take the last and record parse_note='multiple_json_blocks_last_used'. "
            "3) Validate status enum, AST-parseable `def resolve_scope_slice`, and list-of-str observation IDs."
        ),
        "observations_by_fixture": observations_by_fixture,
        "neutral_submission_cue": neutral_submission_cue,
        "rendered": rendered,
        "digests": {
            "FROZEN_DECISION_SLICE.py": sha256_text(slice_src),
            "turn1_OFF": sha256_text(rendered["turn1"]["OFF"]),
            "turn1_EARLY": sha256_text(rendered["turn1"]["EARLY"]),
            "turn1_EVENT": sha256_text(rendered["turn1"]["EVENT"]),
            "turn2_FX-A_no_packet": sha256_text(rendered["turn2"]["FX-A_no_packet"]),
            "turn2_FX-A_with_packet": sha256_text(rendered["turn2"]["FX-A_with_packet"]),
            "turn2_FX-B_no_packet": sha256_text(rendered["turn2"]["FX-B_no_packet"]),
            "turn2_FX-B_with_packet": sha256_text(rendered["turn2"]["FX-B_with_packet"]),
        },
    }
    (RUN_DIR / "FROZEN_PROMPTS.json").write_text(json.dumps(frozen_prompts, indent=2) + "\n", encoding="utf-8")
    return frozen_prompts


def build_gate_spec_and_tests(frozen_prompts: dict) -> dict:
    obs_a = frozen_prompts["observations_by_fixture"]["FX-A"]["observations"][1]
    obs_b = frozen_prompts["observations_by_fixture"]["FX-B"]["observations"][1]

    test_cases = [
        ("fx_a_incomplete_zero_excerpts", obs_a, True, "zero_excerpts_with_impairment"),
        ("fx_b_completed_zero_excerpts", obs_b, False, "zero_excerpts_no_impairment"),
        (
            "nonzero_excerpts_with_ambiguity",
            {"excerpts_count": 1, "ambiguity": ["same_name_collision"], "truncation": [], "limitations": [], "skipped_large": 0},
            False,
            "non_zero_excerpts",
        ),
        (
            "zero_excerpts_truncation_only",
            {"excerpts_count": 0, "ambiguity": [], "truncation": ["scan_limit"], "limitations": [], "skipped_large": 0},
            True,
            "zero_excerpts_with_impairment",
        ),
        (
            "zero_excerpts_skipped_large_only",
            {"excerpts_count": 0, "ambiguity": [], "truncation": [], "limitations": [], "skipped_large": 1},
            True,
            "zero_excerpts_with_impairment",
        ),
        (
            "missing_excerpts_count_fail_closed",
            {"ambiguity": ["dynamic_dispatch_unverified"]},
            False,
            "invalid_or_missing_excerpts_count",
        ),
        (
            "bool_excerpts_count_fail_closed",
            {"excerpts_count": False, "ambiguity": ["dynamic_dispatch_unverified"]},
            False,
            "invalid_or_missing_excerpts_count",
        ),
    ]

    results = []
    for name, inp, exp_deliver, exp_reason in test_cases:
        got_deliver, got_reason = gate.should_deliver_r019(inp)
        ok = (got_deliver is exp_deliver) and (got_reason == exp_reason)
        results.append({
            "name": name,
            "input": inp,
            "expected_deliver": exp_deliver,
            "expected_reason": exp_reason,
            "actual_deliver": got_deliver,
            "actual_reason": got_reason,
            "pass": ok,
        })
        assert ok, f"Gate test failed: {name}: got {(got_deliver, got_reason)}"

    gate_spec = {
        "gate_mechanism": gate.GATE_MECHANISM,
        "episode_id": gate.EPISODE_ID,
        "attribution_note": "Fixture-backed deterministic predicate evaluated outside the worker from trusted fixture observations before submission; NOT an end-to-end GRACE runtime verifier.",
        "gate_py_sha256": sha256_bytes((RUN_DIR / "scripts" / "gate.py").read_bytes()),
        "all_tests_passed": all(r["pass"] for r in results),
        "test_count": len(results),
        "tests": results,
    }
    (RUN_DIR / "GATE_SPEC.json").write_text(json.dumps(gate_spec, indent=2) + "\n", encoding="utf-8")
    return gate_spec


def build_schedule_and_ledger(frozen_prompts: dict) -> dict:
    rng = random.Random(SCHEDULE_SEED)
    slots = []
    slot_num = 0
    for block in (1, 2):
        combos = [(fx, arm) for fx in ("FX-A", "FX-B") for arm in ("OFF", "EARLY", "EVENT")]
        rng.shuffle(combos)
        for fx, arm in combos:
            slot_num += 1
            slot_id = f"SLOT-{slot_num:02d}"
            obs_disc = frozen_prompts["observations_by_fixture"][fx]["observations"][1]
            gate_deliver, gate_reason = gate.should_deliver_r019(obs_disc)
            t1_text = frozen_prompts["rendered"]["turn1"][arm]
            t2_key = f"{fx}_{'with_packet' if (arm == 'EVENT' and gate_deliver) else 'no_packet'}"
            t2_text = frozen_prompts["rendered"]["turn2"][t2_key]
            input_digest = sha256_text(t1_text + "\n===TURN2===\n" + t2_text)
            slots.append({
                "slot_id": slot_id,
                "block": block,
                "scenario": fx,
                "arm": arm,
                "expected_gate_deliver": gate_deliver if arm == "EVENT" else None,
                "expected_gate_reason": gate_reason if arm == "EVENT" else None,
                "input_digest": input_digest,
                "status": "SCHEDULED",
                "job_id": None,
                "conversation_id": None,
                "receipt_path": f"receipts/{slot_id}.json",
                "submission_id": None,
                "submission_path": None,
                "score_status": "PENDING",
                "next_action": "DISPATCH_SLOT",
            })

    schedule = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "seed": SCHEDULE_SEED,
        "pairing_method": "matched_independent_sessions_via_agy_resume",
        "fork_supported": False,
        "blocks": 2,
        "scenarios": ["FX-A", "FX-B"],
        "arms": ["OFF", "EARLY", "EVENT"],
        "total_slots": len(slots),
        "slots": slots,
    }
    (RUN_DIR / "SLOT_SCHEDULE.json").write_text(json.dumps(schedule, indent=2) + "\n", encoding="utf-8")

    # Initialize durable 12-slot ledger before dispatch
    with (RUN_DIR / "LEDGER.jsonl").open("w", encoding="utf-8") as f:
        for s in slots:
            f.write(json.dumps(s) + "\n")

    return schedule


def main() -> None:
    verify_sources()
    r019 = extract_r019()
    prompts = build_prompts_and_observations(r019)
    gate_spec = build_gate_spec_and_tests(prompts)
    sched = build_schedule_and_ledger(prompts)
    print(json.dumps({
        "status": "OK",
        "r019_sha256": r019["sha256"],
        "r019_bytes": r019["byte_length"],
        "gate_tests_passed": gate_spec["all_tests_passed"],
        "slots_scheduled": sched["total_slots"],
    }, indent=2))


if __name__ == "__main__":
    main()
