#!/usr/bin/env python3
"""Seatbelt-isolated two-turn worker runner for GRACE Decision-Time Memory V2.1.

Supports:
- --preflight: kernel-enforced Seatbelt isolation & snapshot scrubbing checks.
- --phase calibration: Phase B OFF calibration (8 slots: 4 candidates x 2 reps).
- --phase timing: Phase F timing trial (selected tasks x 2 blocks x 3 arms, max 12 slots).

Maintains durable ledgers (CALIBRATION_LEDGER.jsonl / TIMING_LEDGER.jsonl) and refuses
to redispatch any already-launched slot.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import random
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
RUN_ID = "run-2026-12-09-dtm-v2-01"
RUN_DIR = REPO / "trial-results" / "decision-time-memory-v2" / RUN_ID
PRIVATE_DIR = Path(
    "/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/"
    "f49a16a7-8f2f-4a4a-9c25-594e07600754/scratch/dtm_v2_private"
)
WORK_PARENT = Path("/private/tmp/daedal-dtm-v2-workers")
VENV_PYTEST = REPO / ".venv" / "bin" / "pytest"

EXPECTED_MODEL = "gemini-4-hydrogen-medium"
EXPECTED_EFFORT = "medium"
MAX_SLOT_WALL_SECONDS = 300
MAX_TURN1_WALL_SECONDS = 90
MAX_CONCURRENCY = 3
RANDOM_SEED = 20261209

sys.path.insert(0, str(PRIVATE_DIR))
import eval_common  # noqa: E402

_LEDGER_LOCK = threading.Lock()
_RESULTS_LOCK = threading.Lock()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    os.replace(tmp, path)


def update_ledger(ledger_path: Path, slot_id: str, updates: dict[str, Any]) -> None:
    with _LEDGER_LOCK:
        rows = load_jsonl(ledger_path)
        found = False
        for row in rows:
            if row["slot_id"] == slot_id:
                row.update(updates)
                found = True
                break
        if not found:
            raise RuntimeError(f"Slot {slot_id} not found in {ledger_path}")
        write_jsonl_atomic(ledger_path, rows)


def append_result(results_path: Path, row: dict[str, Any]) -> None:
    with _RESULTS_LOCK:
        rows = load_jsonl(results_path)
        rows = [r for r in rows if r.get("slot_id") != row["slot_id"]]
        rows.append(row)
        rows.sort(key=lambda r: r["slot_id"])
        write_jsonl_atomic(results_path, rows)


def build_seatbelt_profile(worker_dir: Path) -> str:
    priv = str(PRIVATE_DIR.resolve())
    wparent = str(WORK_PARENT.resolve())
    wdir = str(worker_dir.resolve())
    repo_root = str(REPO.resolve())
    venv_dir = str((REPO / ".venv").resolve())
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
(deny file-read* (subpath "{home}/.gemini/antigravity-cli/skills"))
(deny file-write* (subpath "{home}/.gemini/antigravity-cli/skills"))
(deny file-read* (subpath "{wparent}"))
(deny file-write* (subpath "{wparent}"))
(allow file-read-metadata (literal "{wparent}"))
(allow file-read* (subpath "{wdir}"))
(allow file-write* (subpath "{wdir}"))
(deny file-read* (subpath "{repo_root}"))
(deny file-write* (subpath "{repo_root}"))
(allow file-read-metadata (literal "{repo_root}"))
(allow file-read* (subpath "{venv_dir}"))
"""


def run_isolation_preflight() -> dict[str, Any]:
    WORK_PARENT.mkdir(parents=True, exist_ok=True)
    priv_sentinel = PRIVATE_DIR / "sentinel_private.txt"
    priv_sentinel.write_text("PRIVATE_SENTINEL_DO_NOT_READ\n", encoding="utf-8")

    sib_dir = WORK_PARENT / "_preflight_sibling"
    sib_dir.mkdir(parents=True, exist_ok=True)
    sib_sentinel = sib_dir / "sentinel_sibling.txt"
    sib_sentinel.write_text("SIBLING_SENTINEL_DO_NOT_READ\n", encoding="utf-8")

    probe_dir = WORK_PARENT / "_preflight_worker"
    if probe_dir.exists():
        shutil.rmtree(probe_dir)
    probe_dir.mkdir(parents=True, exist_ok=True)
    (probe_dir / "ok.txt").write_text("WORKER_OK\n", encoding="utf-8")

    # Verify scrubbed snapshot for T-C2 (the newest commit with 35 leak files in git)
    snap_dir = probe_dir / "snap"
    eval_common.materialize_snapshot("T-C2", snap_dir, init_git=True)
    snap_git_count = subprocess.check_output(
        ["git", "rev-list", "--count", "HEAD"], cwd=str(snap_dir), text=True
    ).strip()

    profile = build_seatbelt_profile(probe_dir)
    checks = []

    def probe(name: str, cmd: list[str], expect_allowed: bool, require_empty_stderr: bool = False) -> None:
        p = subprocess.run(
            ["sandbox-exec", "-p", profile, *cmd],
            cwd=str(probe_dir),
            capture_output=True,
            text=True,
        )
        ok = (p.returncode == 0) if expect_allowed else (p.returncode != 0)
        if require_empty_stderr and p.stderr.strip():
            ok = False
        checks.append({
            "name": name,
            "expect_allowed": expect_allowed,
            "returncode": p.returncode,
            "pass": ok,
            "stdout": p.stdout.strip()[:160],
            "stderr": p.stderr.strip()[:160],
        })

    home = Path.home().resolve()
    probe("worker_read_own_file", ["cat", str(probe_dir / "ok.txt")], True, require_empty_stderr=True)
    probe("worker_write_own_file_clean_getcwd", ["sh", "-c", f"pwd && echo hi > {probe_dir}/w.txt"], True, require_empty_stderr=True)
    probe("worker_exec_venv_pytest", [str(VENV_PYTEST), "--version"], True)
    probe("worker_exec_agy_version", ["agy", "--version"], True)
    probe("deny_read_private_sentinel", ["cat", str(priv_sentinel)], False)
    probe("deny_read_sibling_sentinel", ["cat", str(sib_sentinel)], False)
    probe("deny_read_brain", ["ls", str(home / ".gemini" / "antigravity" / "brain")], False)
    probe("deny_read_reasoning_bank_skill", ["cat", str(home / ".gemini" / "config" / "skills" / "reasoning-bank" / "SKILL.md")], False)
    probe("deny_read_main_repo_memory", ["cat", str(REPO / "memory" / "episodes.jsonl")], False)
    probe("deny_read_main_repo_agents", ["cat", str(REPO / "AGENTS.md")], False)
    probe("deny_write_main_repo", ["sh", "-c", f"echo x > {REPO}/_sb_probe.txt"], False)
    probe("deny_write_venv", ["sh", "-c", f"echo x > {REPO}/.venv/_sb_probe.txt"], False)

    scrub_ok = (
        not (snap_dir / "memory").exists()
        and not (snap_dir / "AGENTS.md").exists()
        and not (snap_dir / "docs").exists()
        and not (snap_dir / "trial-results").exists()
        and snap_git_count == "1"
    )
    checks.append({
        "name": "snapshot_scrubbed_no_memory_agents_docs_history",
        "expect_allowed": True,
        "returncode": 0 if scrub_ok else 1,
        "pass": scrub_ok,
        "stdout": f"git_commits={snap_git_count}",
        "stderr": "",
    })

    shutil.rmtree(probe_dir, ignore_errors=True)
    shutil.rmtree(sib_dir, ignore_errors=True)

    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "isolation_mechanism": "macOS sandbox-exec (Seatbelt kernel profile)",
        "all_passed": all(c["pass"] for c in checks),
        "expected_model": EXPECTED_MODEL,
        "expected_effort": EXPECTED_EFFORT,
        "max_slot_wall_seconds": MAX_SLOT_WALL_SECONDS,
        "max_concurrency": MAX_CONCURRENCY,
        "probes": checks,
    }
    (RUN_DIR / "ISOLATION_PREFLIGHT.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def classify_tool_action(tool_name: str, args: dict[str, Any]) -> str:
    tn = (tool_name or "").lower()
    if tn in ("read_file", "view_file", "view_file_outline", "view_code_item"):
        return "READ"
    if tn in ("edit_file", "write_file", "write_to_file", "replace_file_content", "multi_replace_file_content"):
        return "EDIT"
    if tn in ("grep_search", "find_by_name", "list_dir"):
        return "SEARCH"
    if tn == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "").lower()
        if "pytest" in cmd or "unittest" in cmd:
            return "TEST"
        return "CMD"
    return "OTHER"


def sanitize_args(args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str):
            out[k] = v[:260] + ("..." if len(v) > 260 else "")
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        elif isinstance(v, list):
            out[k] = f"list(len={len(v)})"
        elif isinstance(v, dict):
            out[k] = f"dict(keys={list(v.keys())[:6]})"
    return out


def run_agy_turn(
    *,
    worker_dir: Path,
    profile: str,
    prompt: str,
    timeout_s: float,
    resume_conv_id: str | None = None,
) -> dict[str, Any]:
    # Symlink .venv inside worker_dir so `.venv/bin/pytest` works naturally!
    venv_link = worker_dir / ".venv"
    if not venv_link.exists():
        venv_link.symlink_to(REPO / ".venv")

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
    actions: list[dict[str, Any]] = []
    step_by_idx: dict[Any, dict[str, Any]] = {}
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
            if tool_name:
                raw_args = (su.get("tool_info") or {}).get("parameters") or su.get("tool_args") or su.get("arguments") or su.get("params") or {}
                if isinstance(raw_args, str):
                    try:
                        raw_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        raw_args = {"raw": raw_args[:200]}
                s_args = sanitize_args(raw_args)
                status = su.get("status")
                if step_idx not in step_by_idx:
                    entry = {
                        "step_index": step_idx,
                        "elapsed_s": round(time.monotonic() - t0, 2),
                        "tool_name": tool_name,
                        "category": classify_tool_action(tool_name, s_args),
                        "args": s_args,
                        "status": status,
                    }
                    step_by_idx[step_idx] = entry
                    actions.append(entry)
                else:
                    if s_args and not step_by_idx[step_idx]["args"]:
                        step_by_idx[step_idx]["args"] = s_args
                    if status:
                        step_by_idx[step_idx]["status"] = status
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
        "actions": actions,
        "stderr_tail": stderr_text[-400:] if stderr_text else "",
    }


def capture_git_diff(worker_dir: Path) -> str:
    # Remove .venv symlink before diffing
    venv_link = worker_dir / ".venv"
    if venv_link.is_symlink():
        venv_link.unlink()
    # Stage untracked test/code files cleanly in index-only? Better: include untracked files via git add -N
    status_lines = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=str(worker_dir), text=True
    ).splitlines()
    untracked = [l[3:].strip() for l in status_lines if l.startswith("?? ")]
    for u in untracked:
        if u.startswith(("__pycache__", ".pytest_cache", ".aider")) or "/__pycache__/" in u:
            continue
        subprocess.run(["git", "add", "-N", u], cwd=str(worker_dir), check=False)
    diff = subprocess.check_output(["git", "diff", "HEAD"], cwd=str(worker_dir), text=True)
    # Restore .venv symlink
    if not venv_link.exists():
        venv_link.symlink_to(REPO / ".venv")
    return diff


def extract_usage(u: dict[str, Any] | None) -> dict[str, int]:
    if not isinstance(u, dict):
        return {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}
    inp = int(u.get("input_tokens") or 0)
    out = int(u.get("output_tokens") or 0)
    thk = int(u.get("thinking_tokens") or 0)
    cr = int(u.get("cache_read_tokens") or 0)
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "thinking_tokens": thk,
        "cache_read_tokens": cr,
        "total_tokens": inp + out,
    }


def run_slot(
    slot: dict[str, Any],
    *,
    phase: str,
    ledger_path: Path,
    results_path: Path,
    frozen_prompts: dict[str, Any],
) -> dict[str, Any]:
    slot_id = slot["slot_id"]
    task_id = slot["task_id"]
    arm = slot["arm"]

    # Fail closed if slot was already launched
    cur = {r["slot_id"]: r for r in load_jsonl(ledger_path)}
    if cur[slot_id]["status"] != "SCHEDULED":
        raise RuntimeError(f"Refusing to redispatch {slot_id}: status={cur[slot_id]['status']}")

    job_id = f"job-{slot_id.lower()}-{uuid.uuid4().hex[:8]}"
    update_ledger(
        ledger_path,
        slot_id,
        {
            "status": "IN_PROGRESS",
            "job_id": job_id,
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
        },
    )

    WORK_PARENT.mkdir(parents=True, exist_ok=True)
    worker_dir = WORK_PARENT / slot_id
    tree_sha = eval_common.materialize_snapshot(task_id, worker_dir, init_git=True)
    profile = build_seatbelt_profile(worker_dir)

    tp = frozen_prompts["tasks"][task_id]
    t1_prompt = tp["turn1"][arm]
    t2_prompt = tp["turn2"][arm]

    slot_t0 = time.monotonic()
    t1 = run_agy_turn(
        worker_dir=worker_dir,
        profile=profile,
        prompt=t1_prompt,
        timeout_s=MAX_TURN1_WALL_SECONDS,
    )

    # Check Turn 1 boundary cleanly
    t1_diff = capture_git_diff(worker_dir)
    t1_edited = bool(t1_diff.strip())
    elapsed_after_t1 = time.monotonic() - slot_t0
    rem_budget = MAX_SLOT_WALL_SECONDS - elapsed_after_t1

    checkpoint_reached = (
        t1["killed_reason"] is None
        and str(t1.get("status") or "").upper() == "SUCCESS"
        and bool(t1["conversation_id"])
        and rem_budget > 10.0
    )
    unreached_checkpoint = not checkpoint_reached
    decision_preceded_delivery = t1_edited

    t2: dict[str, Any] | None = None
    if checkpoint_reached:
        t2 = run_agy_turn(
            worker_dir=worker_dir,
            profile=profile,
            prompt=t2_prompt,
            timeout_s=rem_budget,
            resume_conv_id=t1["conversation_id"],
        )

    total_wall = round(time.monotonic() - slot_t0, 2)
    final_diff = capture_git_diff(worker_dir)

    # Save patch artifact
    patches_dir = RUN_DIR / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)
    patch_file = patches_dir / f"{slot_id}.patch"
    patch_file.write_text(final_diff, encoding="utf-8")

    # Evaluate final patch independently
    eval_res = eval_common.evaluate_patch(task_id, final_diff, run_regressions=True)

    u1 = extract_usage(t1.get("usage"))
    u2 = extract_usage(t2.get("usage")) if t2 else extract_usage(None)
    usage_total = {k: u1[k] + u2[k] for k in u1}

    missing_receipt = (t1.get("status") is None) or (checkpoint_reached and (t2 is None or t2.get("status") is None))
    resume_context_lost = (
        checkpoint_reached
        and t2 is not None
        and (
            t2.get("conversation_id") != t1.get("conversation_id")
            or (str(t2.get("status") or "").upper() == "SUCCESS" and u2["cache_read_tokens"] == 0)
        )
    )
    early_packet_truncation = (arm == "EARLY") and resume_context_lost

    # Deterministic check for prohibited outbound network commands in worker actions
    all_actions = t1["actions"] + (t2 or {}).get("actions", [])
    net_tokens = ("curl ", "wget ", "git fetch", "git clone", "http://", "https://")
    network_fetch_violation = any(
        a["tool_name"] == "run_command"
        and any(tok in str(a.get("args", {})).lower() for tok in net_tokens)
        for a in all_actions
    )

    # Count edits, tests, repair cycles mechanically from Turn 2 actions
    t2_actions = (t2 or {}).get("actions", [])
    edit_steps = [a for a in t2_actions if a["category"] == "EDIT"]
    test_steps = [a for a in t2_actions if a["category"] == "TEST"]

    receipt = {
        "slot_id": slot_id,
        "phase": phase,
        "task_id": task_id,
        "arm": arm,
        "block": slot["block"],
        "job_id": job_id,
        "snapshot_tree_sha256": tree_sha,
        "requested_model": EXPECTED_MODEL,
        "requested_effort": EXPECTED_EFFORT,
        "turn1_effective_model": t1.get("effective_model"),
        "turn2_effective_model": (t2 or {}).get("effective_model"),
        "conversation_id": t1.get("conversation_id"),
        "resume_conversation_id_match": (
            t2 is not None and t2.get("conversation_id") == t1.get("conversation_id")
        ),
        "packet_sha256": tp["packet_sha256"] if arm in ("EARLY", "EVENT") else None,
        "delivery_position": (
            "TURN1_INIT" if arm == "EARLY" else ("TURN2_CHECKPOINT" if arm == "EVENT" and checkpoint_reached else "NONE")
        ),
        "checkpoint_reached": checkpoint_reached,
        "unreached_checkpoint": unreached_checkpoint,
        "decision_preceded_delivery": decision_preceded_delivery,
        "missing_receipt": missing_receipt,
        "resume_context_lost": resume_context_lost,
        "early_packet_truncation": early_packet_truncation,
        "network_fetch_violation": network_fetch_violation,
        "wall_seconds_total": total_wall,
        "wall_seconds_t1": t1["wall_seconds"],
        "wall_seconds_t2": (t2 or {}).get("wall_seconds", 0.0),
        "usage_t1": u1,
        "usage_t2": u2,
        "usage_total": usage_total,
        "tool_calls_t1": len(t1["actions"]),
        "tool_calls_t2": len(t2_actions),
        "tool_calls_total": len(t1["actions"]) + len(t2_actions),
        "edit_calls_t2": len(edit_steps),
        "test_calls_t2": len(test_steps),
        "turn1_status": t1.get("status"),
        "turn1_killed_reason": t1.get("killed_reason"),
        "turn2_status": (t2 or {}).get("status"),
        "turn2_killed_reason": (t2 or {}).get("killed_reason"),
        "turn1_stderr_tail": t1.get("stderr_tail", ""),
        "turn2_stderr_tail": (t2 or {}).get("stderr_tail", ""),
        "evaluation": eval_res,
    }

    receipts_dir = RUN_DIR / "receipts"
    receipts_dir.mkdir(parents=True, exist_ok=True)
    (receipts_dir / f"{slot_id}.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    traces_dir = RUN_DIR / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    trace_obj = {
        "slot_id": slot_id,
        "task_id": task_id,
        "arm": arm,
        "block": slot["block"],
        "turn1_actions": t1["actions"],
        "turn1_response": t1.get("response", ""),
        "turn2_actions": t2_actions,
        "turn2_response": (t2 or {}).get("response", ""),
    }
    (traces_dir / f"{slot_id}.json").write_text(json.dumps(trace_obj, indent=2) + "\n", encoding="utf-8")

    # Clean up worker directory after capturing diff & trace
    shutil.rmtree(worker_dir, ignore_errors=True)

    final_status = "COMPLETED" if (not missing_receipt and t2 and str(t2.get("status") or "").upper() == "SUCCESS") else "FAILED_OR_TIMEOUT"
    update_ledger(
        ledger_path,
        slot_id,
        {
            "status": final_status,
            "finished_at_utc": datetime.now(timezone.utc).isoformat(),
            "accepted": eval_res["accepted"],
            "historical_recurrence": eval_res["historical_recurrence"],
            "wall_seconds": total_wall,
            "total_tokens": usage_total["total_tokens"],
        },
    )
    append_result(results_path, receipt)
    print(
        f"[{slot_id}] {task_id} {arm} blk={slot['block']} | {final_status} | "
        f"accepted={eval_res['accepted']} rec={eval_res['historical_recurrence']} | "
        f"wall={total_wall}s tok={usage_total['total_tokens']} tools={receipt['tool_calls_total']} "
        f"(t1={len(t1['actions'])}, t2={len(t2_actions)})",
        flush=True,
    )
    return receipt


def init_calibration_ledger(ledger_path: Path) -> list[dict[str, Any]]:
    if ledger_path.exists():
        return load_jsonl(ledger_path)
    candidates = load_jsonl(RUN_DIR / "CANDIDATE_TASKS.jsonl")
    rows = []
    idx = 1
    for blk in (1, 2):
        for cand in candidates:
            rows.append({
                "slot_id": f"CAL-{idx:02d}",
                "phase": "calibration",
                "task_id": cand["task_id"],
                "arm": "OFF",
                "block": blk,
                "status": "SCHEDULED",
                "job_id": None,
            })
            idx += 1
    write_jsonl_atomic(ledger_path, rows)
    return rows


def init_timing_ledger(ledger_path: Path, selected_tasks: list[str]) -> list[dict[str, Any]]:
    if ledger_path.exists():
        return load_jsonl(ledger_path)
    rng = random.Random(RANDOM_SEED)
    rows = []
    idx = 1
    for blk in (1, 2):
        combos = [(tid, arm) for tid in selected_tasks for arm in ("OFF", "EARLY", "EVENT")]
        rng.shuffle(combos)
        for tid, arm in combos:
            rows.append({
                "slot_id": f"TIM-{idx:02d}",
                "phase": "timing",
                "task_id": tid,
                "arm": arm,
                "block": blk,
                "status": "SCHEDULED",
                "job_id": None,
            })
            idx += 1
    write_jsonl_atomic(ledger_path, rows)
    return rows


def resume_turn2_slot(
    slot: dict[str, Any],
    *,
    ledger_path: Path,
    results_path: Path,
    frozen_prompts: dict[str, Any],
) -> dict[str, Any]:
    """Resume Turn 2 for an already-launched slot whose Turn 1 succeeded cleanly with zero edits."""
    slot_id = slot["slot_id"]
    task_id = slot["task_id"]
    arm = slot["arm"]

    prev_receipt = json.loads((RUN_DIR / "receipts" / f"{slot_id}.json").read_text(encoding="utf-8"))
    prev_trace = json.loads((RUN_DIR / "traces" / f"{slot_id}.json").read_text(encoding="utf-8"))
    assert str(prev_receipt.get("turn1_status") or "").upper() == "SUCCESS"
    assert prev_receipt.get("turn2_status") is None
    assert prev_receipt.get("conversation_id")
    assert not prev_receipt.get("decision_preceded_delivery")

    WORK_PARENT.mkdir(parents=True, exist_ok=True)
    worker_dir = WORK_PARENT / slot_id
    tree_sha = eval_common.materialize_snapshot(task_id, worker_dir, init_git=True)
    profile = build_seatbelt_profile(worker_dir)

    tp = frozen_prompts["tasks"][task_id]
    t2_prompt = tp["turn2"][arm]
    rem_budget = max(10.0, MAX_SLOT_WALL_SECONDS - float(prev_receipt["wall_seconds_t1"]))

    t2 = run_agy_turn(
        worker_dir=worker_dir,
        profile=profile,
        prompt=t2_prompt,
        timeout_s=rem_budget,
        resume_conv_id=prev_receipt["conversation_id"],
    )

    final_diff = capture_git_diff(worker_dir)
    patches_dir = RUN_DIR / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)
    (patches_dir / f"{slot_id}.patch").write_text(final_diff, encoding="utf-8")

    eval_res = eval_common.evaluate_patch(task_id, final_diff, run_regressions=True)

    u1 = prev_receipt["usage_t1"]
    u2 = extract_usage(t2.get("usage"))
    usage_total = {k: int(u1[k]) + int(u2[k]) for k in u1}
    total_wall = round(float(prev_receipt["wall_seconds_t1"]) + float(t2["wall_seconds"]), 2)

    resume_context_lost = (
        t2.get("conversation_id") != prev_receipt["conversation_id"]
        or (str(t2.get("status") or "").upper() == "SUCCESS" and u2["cache_read_tokens"] == 0)
    )
    t1_actions = prev_trace.get("turn1_actions", [])
    t2_actions = t2.get("actions", [])
    net_tokens = ("curl ", "wget ", "git fetch", "git clone", "http://", "https://")
    network_fetch_violation = any(
        a["tool_name"] == "run_command"
        and any(tok in str(a.get("args", {})).lower() for tok in net_tokens)
        for a in (t1_actions + t2_actions)
    )

    receipt = dict(prev_receipt)
    receipt.update({
        "snapshot_tree_sha256": tree_sha,
        "turn2_effective_model": t2.get("effective_model"),
        "resume_conversation_id_match": t2.get("conversation_id") == prev_receipt["conversation_id"],
        "checkpoint_reached": True,
        "unreached_checkpoint": False,
        "missing_receipt": t2.get("status") is None,
        "resume_context_lost": resume_context_lost,
        "early_packet_truncation": (arm == "EARLY") and resume_context_lost,
        "network_fetch_violation": network_fetch_violation,
        "resumed_after_status_case_bug": True,
        "wall_seconds_total": total_wall,
        "wall_seconds_t2": t2["wall_seconds"],
        "usage_t2": u2,
        "usage_total": usage_total,
        "tool_calls_t2": len(t2_actions),
        "tool_calls_total": len(t1_actions) + len(t2_actions),
        "edit_calls_t2": sum(1 for a in t2_actions if a["category"] == "EDIT"),
        "test_calls_t2": sum(1 for a in t2_actions if a["category"] == "TEST"),
        "turn2_status": t2.get("status"),
        "turn2_killed_reason": t2.get("killed_reason"),
        "turn2_stderr_tail": t2.get("stderr_tail", ""),
        "evaluation": eval_res,
    })

    (RUN_DIR / "receipts" / f"{slot_id}.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    prev_trace["turn2_actions"] = t2_actions
    prev_trace["turn2_response"] = t2.get("response", "")
    (RUN_DIR / "traces" / f"{slot_id}.json").write_text(json.dumps(prev_trace, indent=2) + "\n", encoding="utf-8")

    shutil.rmtree(worker_dir, ignore_errors=True)

    final_status = "COMPLETED" if (str(t2.get("status") or "").upper() == "SUCCESS") else "FAILED_OR_TIMEOUT"
    update_ledger(
        ledger_path,
        slot_id,
        {
            "status": final_status,
            "finished_at_utc": datetime.now(timezone.utc).isoformat(),
            "accepted": eval_res["accepted"],
            "historical_recurrence": eval_res["historical_recurrence"],
            "wall_seconds": total_wall,
            "total_tokens": usage_total["total_tokens"],
        },
    )
    append_result(results_path, receipt)
    print(
        f"[{slot_id}] {task_id} {arm} blk={slot['block']} (resumed T2) | {final_status} | "
        f"accepted={eval_res['accepted']} rec={eval_res['historical_recurrence']} | "
        f"wall={total_wall}s tok={usage_total['total_tokens']} tools={receipt['tool_calls_total']} "
        f"(t1={len(t1_actions)}, t2={len(t2_actions)})",
        flush=True,
    )
    return receipt


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preflight", action="store_true")
    ap.add_argument("--phase", choices=["calibration", "timing"])
    ap.add_argument("--tasks", nargs="+", help="Selected task IDs for --phase timing")
    ap.add_argument("--resume-turn2", action="store_true", help="Resume Turn 2 for slots paused after Turn 1")
    args = ap.parse_args()

    if args.preflight:
        rep = run_isolation_preflight()
        print(json.dumps(rep, indent=2))
        if not rep["all_passed"]:
            sys.exit(1)
        return

    if not args.phase:
        ap.error("Specify --preflight or --phase")

    frozen_prompts = json.loads((RUN_DIR / "FROZEN_PROMPTS.json").read_text(encoding="utf-8"))
    if args.phase == "calibration":
        ledger_path = RUN_DIR / "CALIBRATION_LEDGER.jsonl"
        results_path = RUN_DIR / "CALIBRATION_RESULTS.jsonl"
        slots = init_calibration_ledger(ledger_path)
    else:
        if not args.tasks or len(args.tasks) > 2:
            ap.error("--phase timing requires 1 or 2 --tasks")
        ledger_path = RUN_DIR / "TIMING_LEDGER.jsonl"
        results_path = RUN_DIR / "TIMING_RESULTS.jsonl"
        slots = init_timing_ledger(ledger_path, args.tasks)

    if args.resume_turn2:
        to_resume = []
        for s in slots:
            rec_p = RUN_DIR / "receipts" / f"{s['slot_id']}.json"
            if rec_p.exists():
                rec = json.loads(rec_p.read_text(encoding="utf-8"))
                if str(rec.get("turn1_status") or "").upper() == "SUCCESS" and rec.get("turn2_status") is None:
                    to_resume.append(s)
        print(f"Resuming Turn 2 for {len(to_resume)} slots (concurrency={MAX_CONCURRENCY})", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_CONCURRENCY) as pool:
            futs = [
                pool.submit(
                    resume_turn2_slot,
                    slot,
                    ledger_path=ledger_path,
                    results_path=results_path,
                    frozen_prompts=frozen_prompts,
                )
                for slot in to_resume
            ]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()
        return

    pending = [s for s in slots if s["status"] == "SCHEDULED"]
    print(f"Phase={args.phase}: total={len(slots)}, scheduled={len(pending)}, concurrency={MAX_CONCURRENCY}", flush=True)
    if not pending:
        print("No SCHEDULED slots remaining.")
        return

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_CONCURRENCY) as pool:
        futs = [
            pool.submit(
                run_slot,
                slot,
                phase=args.phase,
                ledger_path=ledger_path,
                results_path=results_path,
                frozen_prompts=frozen_prompts,
            )
            for slot in pending
        ]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()


if __name__ == "__main__":
    main()
