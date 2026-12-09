#!/usr/bin/env python3
"""Multi-turn Seatbelt-isolated decision runner for the GRACE decision-time memory pilot.

Executes up to 3 simultaneous Hydrogen Medium workers with 90s per-slot budget,
durable 12-slot ledger, exact ordered delivery receipts, and anonymous submission export.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = REPO / "trial-results" / "decision-time-memory-pilot" / "run-2026-12-08-dtmp-01"
PRIVATE_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/cfd6a538-08ea-4fef-8c02-b69112d4943e/scratch/dtmp_private")
WORK_PARENT = Path("/private/tmp/daedal-dtmp-workers")

SOURCE_COMMIT = "880ccc8f8c05664e58020a477f353f97eb6c7465"
EXPECTED_MODEL = "gemini-4-hydrogen-medium"
EXPECTED_EFFORT = "medium"
MAX_SLOT_WALL_SECONDS = 90
MAX_CONCURRENCY = 3

sys.path.insert(0, str(RUN_DIR / "scripts"))
import gate  # noqa: E402

_LEDGER_LOCK = threading.Lock()
_MAP_LOCK = threading.Lock()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def approx_tokens(text: str) -> int:
    return max(0, (len(text.encode("utf-8")) + 3) // 4)


def load_ledger() -> list[dict[str, Any]]:
    path = RUN_DIR / "LEDGER.jsonl"
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def update_ledger_entry(slot_id: str, updates: dict[str, Any]) -> None:
    with _LEDGER_LOCK:
        rows = load_ledger()
        found = False
        for row in rows:
            if row["slot_id"] == slot_id:
                row.update(updates)
                found = True
                break
        if not found:
            raise RuntimeError(f"Slot {slot_id} not found in LEDGER.jsonl")
        tmp = RUN_DIR / "LEDGER.jsonl.tmp"
        with tmp.open("w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        os.replace(tmp, RUN_DIR / "LEDGER.jsonl")


def record_private_submission_map(submission_id: str, meta: dict[str, Any]) -> None:
    with _MAP_LOCK:
        map_path = PRIVATE_DIR / "submission_map.json"
        data = json.loads(map_path.read_text(encoding="utf-8")) if map_path.exists() else {}
        data[submission_id] = meta
        tmp = PRIVATE_DIR / "submission_map.json.tmp"
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, map_path)


def build_seatbelt_profile(worker_dir: Path) -> str:
    priv = str(PRIVATE_DIR.resolve())
    wparent = str(WORK_PARENT.resolve())
    wdir = str(worker_dir.resolve())
    repo_root = str(REPO.resolve())
    home = str(Path.home().resolve())
    return f"""(version 1)
(allow default)
(deny file-read* (subpath "{priv}"))
(deny file-write* (subpath "{priv}"))
(deny file-read* (subpath "{home}/.gemini/antigravity/brain"))
(deny file-write* (subpath "{home}/.gemini/antigravity/brain"))
(deny file-read* (subpath "{home}/.gemini/antigravity-cli/brain"))
(deny file-write* (subpath "{home}/.gemini/antigravity-cli/brain"))
(deny file-read* (subpath "{home}/.gemini/config/skills"))
(deny file-write* (subpath "{home}/.gemini/config/skills"))
(deny file-read* (subpath "{home}/.gemini/skills"))
(deny file-write* (subpath "{home}/.gemini/skills"))
(deny file-read* (subpath "{wparent}"))
(deny file-write* (subpath "{wparent}"))
(allow file-read-metadata (literal "{wparent}"))
(allow file-read* (subpath "{wdir}"))
(allow file-write* (subpath "{wdir}"))
(deny file-read* (subpath "{repo_root}"))
(deny file-write* (subpath "{repo_root}"))
(allow file-read-metadata (literal "{repo_root}"))
"""


def materialize_worker_workspace(worker_dir: Path) -> str:
    """Create a minimal scrubbed workspace with ONLY aider/local_callers.py and FROZEN_DECISION_SLICE.py."""
    if worker_dir.exists():
        shutil.rmtree(worker_dir)
    aider_dir = worker_dir / "aider"
    aider_dir.mkdir(parents=True, exist_ok=True)
    (aider_dir / "__init__.py").write_text("", encoding="utf-8")
    raw_lc = subprocess.check_output(
        ["git", "show", f"{SOURCE_COMMIT}:aider/local_callers.py"],
        cwd=str(REPO),
    )
    (aider_dir / "local_callers.py").write_bytes(raw_lc)
    slice_bytes = (RUN_DIR / "FROZEN_DECISION_SLICE.py").read_bytes()
    (worker_dir / "FROZEN_DECISION_SLICE.py").write_bytes(slice_bytes)
    return hashlib.sha256(raw_lc + slice_bytes).hexdigest()


def parse_structured_submission(response_text: str) -> tuple[bool, dict[str, Any] | None, str | None, str | None]:
    """Frozen parsing rule for worker JSON submissions."""
    text = (response_text or "").strip()
    if not text:
        return False, None, "empty_response", None

    required = {"status", "code", "supporting_observation_ids"}

    def _valid_obj(obj: Any) -> bool:
        return (
            isinstance(obj, dict)
            and required.issubset(obj.keys())
            and isinstance(obj["status"], str)
            and isinstance(obj["code"], str)
            and isinstance(obj["supporting_observation_ids"], list)
        )

    # 1) Whole response is JSON
    try:
        obj = json.loads(text)
        if _valid_obj(obj):
            return True, obj, None, "raw_json"
    except json.JSONDecodeError:
        pass

    # 2) Fenced ```json ... ``` or ``` ... ``` blocks
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    valid_objs = []
    for blk in blocks:
        blk_s = blk.strip()
        if not blk_s.startswith("{"):
            continue
        try:
            obj = json.loads(blk_s)
            if _valid_obj(obj):
                valid_objs.append(obj)
        except json.JSONDecodeError:
            continue

    if len(valid_objs) == 1:
        return True, valid_objs[0], None, "single_fenced_json"
    if len(valid_objs) > 1:
        return True, valid_objs[-1], None, "multiple_json_blocks_last_used"

    # 3) Fallback: locate outermost {...} object
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if _valid_obj(obj):
                return True, obj, None, "braced_json_extract"
        except json.JSONDecodeError:
            pass

    return False, None, "no_valid_submission_json_found", None


def run_agy_turn(
    *,
    worker_dir: Path,
    profile: str,
    prompt: str,
    timeout_s: float,
    resume_conv_id: str | None = None,
) -> dict[str, Any]:
    cmd = [
        "sandbox-exec",
        "-p",
        profile,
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
        f"{max(5, int(timeout_s))}s",
    ]
    if resume_conv_id:
        cmd.extend(["--resume", resume_conv_id])
    cmd.append(f"-p={prompt}")

    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=str(worker_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    init_model = None
    conv_id = None
    final_result = None
    tool_calls: list[dict[str, Any]] = []
    seen_steps: set[Any] = set()
    killed_reason: str | None = None

    assert proc.stdout is not None
    while True:
        elapsed = time.monotonic() - t0
        if elapsed > timeout_s + 5:
            killed_reason = "wall_timeout"
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            break
        ready, _, _ = select.select([proc.stdout], [], [], 0.5)
        if not ready:
            if proc.poll() is not None:
                break
            continue
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        s = line.strip()
        if not s:
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        et = ev.get("event")
        if et == "init":
            conv_id = ev.get("conversation_id")
            init_model = (ev.get("init") or {}).get("model")
        elif et == "step_update":
            su = ev.get("step_update") or {}
            step_idx = su.get("step_index")
            tool_name = su.get("tool_name")
            if tool_name and step_idx not in seen_steps:
                seen_steps.add(step_idx)
                tool_calls.append({"step_index": step_idx, "tool_name": tool_name})
        elif et == "result":
            final_result = ev.get("result")

    try:
        stderr_text = proc.stderr.read() if proc.stderr else ""
    except Exception:
        stderr_text = ""
    rc = proc.wait()
    wall = round(time.monotonic() - t0, 2)

    return {
        "exit_code": rc,
        "killed_reason": killed_reason,
        "wall_seconds": wall,
        "conversation_id": conv_id or (final_result or {}).get("conversation_id"),
        "effective_model": init_model,
        "status": (final_result or {}).get("status"),
        "response": (final_result or {}).get("response", ""),
        "usage": (final_result or {}).get("usage"),
        "num_turns": (final_result or {}).get("num_turns"),
        "tool_calls": tool_calls,
        "stderr_tail": stderr_text[-400:] if stderr_text else "",
    }


def run_slot(slot: dict[str, Any], frozen_prompts: dict[str, Any], r019_meta: dict[str, Any]) -> dict[str, Any]:
    slot_id = slot["slot_id"]
    arm = slot["arm"]
    scenario = slot["scenario"]
    block = slot["block"]

    # Fail closed if slot was already dispatched
    current_rows = {r["slot_id"]: r for r in load_ledger()}
    if current_rows[slot_id]["status"] != "SCHEDULED":
        raise RuntimeError(f"Refusing to redispatch {slot_id}: current status={current_rows[slot_id]['status']}")

    job_id = f"job-{slot_id.lower()}-{uuid.uuid4().hex[:8]}"
    update_ledger_entry(
        slot_id,
        {
            "status": "IN_PROGRESS",
            "job_id": job_id,
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "next_action": "AWAIT_COMPLETION",
        },
    )

    WORK_PARENT.mkdir(parents=True, exist_ok=True)
    worker_dir = WORK_PARENT / slot_id
    ws_sha = materialize_worker_workspace(worker_dir)
    profile = build_seatbelt_profile(worker_dir)

    r019_exact = r019_meta["exact_text"]
    t1_prompt = frozen_prompts["rendered"]["turn1"][arm]

    slot_t0 = time.monotonic()
    t1 = run_agy_turn(
        worker_dir=worker_dir,
        profile=profile,
        prompt=t1_prompt,
        timeout_s=min(60.0, MAX_SLOT_WALL_SECONDS - 10.0),
    )

    # Evaluate external fixture-backed gate outside worker before Turn 2
    obs_02 = frozen_prompts["observations_by_fixture"][scenario]["observations"][1]
    if arm == "EVENT":
        gate_deliver, gate_reason = gate.should_deliver_r019(obs_02)
        gate_evaluated = True
        deliver_in_t2 = gate_deliver
    else:
        gate_deliver, gate_reason = None, None
        gate_evaluated = False
        deliver_in_t2 = False

    t2_key = f"{scenario}_{'with_packet' if deliver_in_t2 else 'no_packet'}"
    t2_prompt = frozen_prompts["rendered"]["turn2"][t2_key]

    elapsed_after_t1 = time.monotonic() - slot_t0
    rem_budget = MAX_SLOT_WALL_SECONDS - elapsed_after_t1

    t2: dict[str, Any] | None = None
    slot_error: str | None = None

    if t1["killed_reason"] == "wall_timeout":
        slot_error = "timeout_turn1"
    elif t1["exit_code"] != 0 or not t1["conversation_id"] or t1["status"] != "SUCCESS":
        slot_error = f"worker_error_turn1: rc={t1['exit_code']} status={t1['status']}"
    elif rem_budget < 8.0:
        slot_error = "timeout_before_turn2"
    else:
        t2 = run_agy_turn(
            worker_dir=worker_dir,
            profile=profile,
            prompt=t2_prompt,
            timeout_s=rem_budget,
            resume_conv_id=t1["conversation_id"],
        )
        if t2["killed_reason"] == "wall_timeout":
            slot_error = "timeout_turn2"
        elif t2["exit_code"] != 0 or t2["status"] != "SUCCESS":
            slot_error = f"worker_error_turn2: rc={t2['exit_code']} status={t2['status']}"

    total_wall = round(time.monotonic() - slot_t0, 2)

    # Verify delivery & measure context distance
    t1_has_r019 = r019_exact in t1_prompt
    t2_has_r019 = r019_exact in t2_prompt
    same_conv = bool(t2 and t1["conversation_id"] and t2["conversation_id"] == t1["conversation_id"])
    t1_usage = t1.get("usage") or {}
    t2_usage = (t2 or {}).get("usage") or {}

    # Compute intervening distance from end of delivered R-019 to "Final Submission Request:"
    cue_marker = "Final Submission Request:"
    end_delim = "<<<END_HISTORICAL_EPISODE>>>"
    delivery_position = "NONE"
    intervening_turns = None
    intervening_tool_calls = None
    intervening_chars = None
    intervening_approx_tokens = None
    delivery_valid = True

    if arm == "EARLY":
        delivery_position = "TURN1_INIT"
        if not t1_has_r019 or t2_has_r019 or not same_conv:
            delivery_valid = False
        after_r019_t1 = t1_prompt.split(end_delim, 1)[1] if end_delim in t1_prompt else ""
        before_cue_t2 = t2_prompt.split(cue_marker, 1)[0] if cue_marker in t2_prompt else ""
        intervening_turns = 1
        intervening_tool_calls = len(t1["tool_calls"])
        intervening_chars = len(after_r019_t1) + len(t1["response"]) + len(before_cue_t2)
        intervening_approx_tokens = (
            approx_tokens(after_r019_t1)
            + int(t1_usage.get("output_tokens") or approx_tokens(t1["response"]))
            + approx_tokens(before_cue_t2)
        )
        # Verify Turn 1 remained in accessible context during Turn 2
        t2_ctx_tokens = int(t2_usage.get("cache_read_tokens") or 0) + int(t2_usage.get("input_tokens") or 0)
        if t2 and t2_ctx_tokens == 0:
            delivery_valid = False
    elif arm == "EVENT":
        expected_deliv = slot["expected_gate_deliver"]
        if gate_deliver != expected_deliv:
            delivery_valid = False
        if deliver_in_t2:
            delivery_position = "TURN2_PRE_SUBMISSION"
            if t1_has_r019 or not t2_has_r019 or not same_conv:
                delivery_valid = False
            after_r019_t2 = t2_prompt.split(end_delim, 1)[1] if end_delim in t2_prompt else ""
            between = after_r019_t2.split(cue_marker, 1)[0] if cue_marker in after_r019_t2 else ""
            intervening_turns = 0
            intervening_tool_calls = 0
            intervening_chars = len(between)
            intervening_approx_tokens = approx_tokens(between)
        else:
            delivery_position = "WITHHELD_BY_GATE"
            if t1_has_r019 or t2_has_r019 or not same_conv:
                delivery_valid = False
    else:  # OFF
        delivery_position = "NONE"
        if t1_has_r019 or t2_has_r019 or not same_conv:
            delivery_valid = False

    # Parse structured submission from Turn 2
    parse_ok = False
    parsed_obj = None
    parse_err = None
    parse_note = None
    if t2 and slot_error is None:
        parse_ok, parsed_obj, parse_err, parse_note = parse_structured_submission(t2["response"])

    submission_id = f"SUB-{uuid.uuid4().hex[:10].upper()}"
    submission_path = f"submissions/{submission_id}.json"
    anon_submission = {
        "submission_id": submission_id,
        "parse_ok": parse_ok,
        "parse_error": parse_err,
        "parse_note": parse_note,
        "status": (parsed_obj or {}).get("status"),
        "code": (parsed_obj or {}).get("code"),
        "supporting_observation_ids": (parsed_obj or {}).get("supporting_observation_ids"),
    }
    (RUN_DIR / submission_path).write_text(json.dumps(anon_submission, indent=2) + "\n", encoding="utf-8")

    # Record private mapping (slot/scenario/arm -> submission_id) outside worker reach
    record_private_submission_map(
        submission_id,
        {
            "slot_id": slot_id,
            "block": block,
            "scenario": scenario,
            "arm": arm,
            "slot_error": slot_error,
            "delivery_valid": delivery_valid,
            "gate_deliver": gate_deliver,
            "expected_gate_deliver": slot["expected_gate_deliver"],
        },
    )

    # Determine final slot execution status
    if slot_error and "timeout" in slot_error:
        final_status = "TIMEOUT"
    elif slot_error:
        final_status = "WORKER_ERROR"
    elif not delivery_valid:
        final_status = "INVALID_DELIVERY"
    elif not parse_ok:
        final_status = "MISSING_SUBMISSION"
    else:
        final_status = "SUBMITTED"

    # Build sanitized receipt (ordered messages, delivery receipt, token/tool/wall telemetry)
    ordered_messages = [
        {
            "index": 1,
            "turn": 1,
            "role": "user",
            "char_length": len(t1_prompt),
            "approx_tokens": approx_tokens(t1_prompt),
            "sha256": sha256_text(t1_prompt),
            "contains_r019_exact_bytes": t1_has_r019,
            "r019_sha256": r019_meta["sha256"] if t1_has_r019 else None,
        },
        {
            "index": 2,
            "turn": 1,
            "role": "assistant",
            "char_length": len(t1["response"]),
            "approx_tokens": approx_tokens(t1["response"]),
            "sha256": sha256_text(t1["response"]),
            "tool_calls": t1["tool_calls"],
            "response_excerpt": t1["response"][:800],
        },
        {
            "index": 3,
            "turn": 2,
            "role": "user",
            "char_length": len(t2_prompt),
            "approx_tokens": approx_tokens(t2_prompt),
            "sha256": sha256_text(t2_prompt),
            "contains_r019_exact_bytes": t2_has_r019,
            "r019_sha256": r019_meta["sha256"] if t2_has_r019 else None,
        },
        {
            "index": 4,
            "turn": 2,
            "role": "assistant",
            "char_length": len((t2 or {}).get("response", "")),
            "approx_tokens": approx_tokens((t2 or {}).get("response", "")),
            "sha256": sha256_text((t2 or {}).get("response", "")),
            "tool_calls": (t2 or {}).get("tool_calls", []),
            "submission_id": submission_id,
            "parse_ok": parse_ok,
            "parse_error": parse_err,
        },
    ]

    receipt = {
        "slot_id": slot_id,
        "block": block,
        "scenario": scenario,
        "arm": arm,
        "job_id": job_id,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": final_status,
        "slot_error": slot_error,
        "workspace_sha256": ws_sha,
        "session_method": "matched_independent_sessions_via_agy_resume",
        "fork_supported": False,
        "requested_model": EXPECTED_MODEL,
        "requested_effort": EXPECTED_EFFORT,
        "turn1_effective_model": t1["effective_model"],
        "turn2_effective_model": (t2 or {}).get("effective_model"),
        "turn1_conversation_id": t1["conversation_id"],
        "turn2_conversation_id": (t2 or {}).get("conversation_id"),
        "same_conversation_verified": same_conv,
        "wall_seconds_total": total_wall,
        "wall_seconds_turn1": t1["wall_seconds"],
        "wall_seconds_turn2": (t2 or {}).get("wall_seconds"),
        "tool_calls_total": len(t1["tool_calls"]) + len((t2 or {}).get("tool_calls", [])),
        "turn1_usage": t1_usage,
        "turn2_usage": t2_usage,
        "combined_usage": {
            "input_tokens": int(t1_usage.get("input_tokens") or 0) + int(t2_usage.get("input_tokens") or 0),
            "output_tokens": int(t1_usage.get("output_tokens") or 0) + int(t2_usage.get("output_tokens") or 0),
            "thinking_tokens": int(t1_usage.get("thinking_tokens") or 0) + int(t2_usage.get("thinking_tokens") or 0),
            "cache_read_tokens": int(t1_usage.get("cache_read_tokens") or 0) + int(t2_usage.get("cache_read_tokens") or 0),
            "total_tokens": int(t1_usage.get("total_tokens") or 0) + int(t2_usage.get("total_tokens") or 0),
        },
        "gate": {
            "mechanism": gate.GATE_MECHANISM,
            "evaluated": gate_evaluated,
            "deliver": gate_deliver,
            "reason": gate_reason,
            "expected_deliver": slot["expected_gate_deliver"],
            "matches_expected": (gate_deliver == slot["expected_gate_deliver"]) if gate_evaluated else None,
        },
        "delivery": {
            "position": delivery_position,
            "valid": delivery_valid,
            "intervening_assistant_turns": intervening_turns,
            "intervening_tool_calls": intervening_tool_calls,
            "intervening_chars": intervening_chars,
            "intervening_approx_tokens": intervening_approx_tokens,
            "turn2_cache_read_tokens": t2_usage.get("cache_read_tokens"),
            "truncation_observed": False,
        },
        "submission_id": submission_id,
        "submission_path": submission_path,
        "ordered_messages": ordered_messages,
        "turn1_stderr_tail": t1["stderr_tail"],
        "turn2_stderr_tail": (t2 or {}).get("stderr_tail", ""),
    }

    receipt_path = RUN_DIR / "receipts" / f"{slot_id}.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    update_ledger_entry(
        slot_id,
        {
            "status": final_status,
            "conversation_id": t1["conversation_id"],
            "submission_id": submission_id,
            "submission_path": submission_path,
            "wall_seconds": total_wall,
            "effective_model": t1["effective_model"],
            "delivery_position": delivery_position,
            "delivery_valid": delivery_valid,
            "completed_at_utc": receipt["completed_at_utc"],
            "next_action": "SCORE_SUBMISSION" if final_status == "SUBMITTED" else "RECORD_NON_SUBMITTED",
        },
    )

    shutil.rmtree(worker_dir, ignore_errors=True)
    return {
        "slot_id": slot_id,
        "block": block,
        "scenario": scenario,
        "arm": arm,
        "status": final_status,
        "wall_seconds": total_wall,
        "tool_calls": receipt["tool_calls_total"],
        "delivery_position": delivery_position,
        "delivery_valid": delivery_valid,
        "submission_id": submission_id,
        "total_tokens": receipt["combined_usage"]["total_tokens"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slots", nargs="*", help="Optional subset of slot IDs to run (default: all SCHEDULED)")
    parser.add_argument("--max-workers", type=int, default=MAX_CONCURRENCY)
    args = parser.parse_args()

    max_workers = min(MAX_CONCURRENCY, max(1, args.max_workers))
    frozen_prompts = json.loads((RUN_DIR / "FROZEN_PROMPTS.json").read_text(encoding="utf-8"))
    r019_meta = json.loads((RUN_DIR / "R019_PACKET.json").read_text(encoding="utf-8"))
    ledger = load_ledger()

    to_run = [
        s for s in ledger
        if s["status"] == "SCHEDULED" and (not args.slots or s["slot_id"] in args.slots)
    ]
    if not to_run:
        print("No SCHEDULED slots to run.")
        return

    print(f"Dispatching {len(to_run)} slots with max_workers={max_workers}...", flush=True)
    summaries = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(run_slot, s, frozen_prompts, r019_meta): s["slot_id"] for s in to_run}
        for fut in concurrent.futures.as_completed(futs):
            sid = futs[fut]
            try:
                res = fut.result()
                summaries.append(res)
                print(json.dumps(res), flush=True)
            except Exception as exc:
                print(json.dumps({"slot_id": sid, "fatal_error": str(exc)}), flush=True)

    print(f"Finished batch: {len(summaries)}/{len(to_run)} slots processed.", flush=True)


if __name__ == "__main__":
    main()
