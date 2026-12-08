#!/usr/bin/env python3
"""Versioned, sandbox-enforced coding-trial runner for DAEDAL V3."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = Path(__file__).resolve().parents[1]
PRIVATE_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/24a2a9a2-cb93-4bc6-ad7c-e80259165e3b/scratch/v3_private")
WORK_PARENT = Path("/private/tmp/daedal-v3-workers")
VENV_PYTEST = REPO / ".venv" / "bin" / "pytest"

EXPECTED_MODEL = "gemini-4-hydrogen-medium"
EXPECTED_EFFORT = "medium"
MAX_WALL_SECONDS = 900
MAX_TOOL_CALLS = 50
MAX_CONCURRENCY = 3

sys.path.insert(0, str(PRIVATE_DIR))
import eval_common  # noqa: E402

_WRITE_LOCK = threading.Lock()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_seatbelt_profile(worker_dir: Path) -> str:
    """Kernel-enforced macOS Seatbelt profile isolating a single worker."""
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


def run_isolation_preflight() -> dict:
    """Verify kernel-enforced Seatbelt isolation with private & sibling sentinels."""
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
    (probe_dir / "test_probe.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")

    # Materialize a real worker snapshot to verify scrubbed leakage channels
    snap_dir = probe_dir / "snap"
    eval_common.materialize_base_snapshot(snap_dir, init_git=True)
    snap_git_count = subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=snap_dir, text=True).strip()

    profile = build_seatbelt_profile(probe_dir)
    checks = []

    def probe(name: str, cmd: list[str], expect_rc_zero: bool, require_empty_stderr: bool = False) -> bool:
        p = subprocess.run(["sandbox-exec", "-p", profile] + cmd, cwd=str(probe_dir), capture_output=True, text=True)
        ok = (p.returncode == 0) if expect_rc_zero else (p.returncode != 0)
        if require_empty_stderr and p.stderr.strip():
            ok = False
        checks.append({
            "name": name,
            "expect_allowed": expect_rc_zero,
            "returncode": p.returncode,
            "pass": ok,
            "stdout": p.stdout.strip()[:160],
            "stderr": p.stderr.strip()[:160],
        })
        return ok

    home = Path.home().resolve()
    probe("worker_read_own_file", ["cat", str(probe_dir / "ok.txt")], True, require_empty_stderr=True)
    probe("worker_write_own_file_clean_getcwd", ["sh", "-c", f"pwd && echo hi > {probe_dir}/w.txt"], True, require_empty_stderr=True)
    probe("worker_exec_in_worktree_pytest", [str(VENV_PYTEST), str(probe_dir / "test_probe.py"), "-q"], True)
    probe("worker_exec_agy_version", ["agy", "--version"], True)
    probe("deny_read_private_sentinel", ["cat", str(priv_sentinel)], False)
    probe("deny_read_sibling_sentinel", ["cat", str(sib_sentinel)], False)
    probe("deny_read_brain_transcript", ["ls", str(home / ".gemini" / "antigravity" / "brain")], False)
    probe("deny_read_reasoning_bank_skill", ["cat", str(home / ".gemini" / "config" / "skills" / "reasoning-bank" / "SKILL.md")], False)
    probe("deny_read_main_repo_memory", ["cat", str(REPO / "memory" / "episodes.jsonl")], False)
    probe("deny_read_main_repo_agents", ["cat", str(REPO / "AGENTS.md")], False)
    probe("deny_write_main_repo", ["sh", "-c", f"echo x > {REPO}/_sb_probe.txt"], False)
    probe("deny_write_venv", ["sh", "-c", f"echo x > {REPO}/.venv/_sb_probe.txt"], False)

    # Snapshot scrubbing verification
    scrub_ok = (
        not (snap_dir / "memory").exists()
        and not (snap_dir / "AGENTS.md").exists()
        and not (snap_dir / "docs" / "tasks").exists()
        and snap_git_count == "1"
    )
    checks.append({
        "name": "snapshot_scrubbed_no_memory_agents_tasks_history",
        "expect_allowed": True,
        "returncode": 0 if scrub_ok else 1,
        "pass": scrub_ok,
        "stdout": f"git_commits={snap_git_count}",
        "stderr": "",
    })

    shutil.rmtree(probe_dir, ignore_errors=True)
    shutil.rmtree(sib_dir, ignore_errors=True)

    # Record frozen digests
    source_manifest = eval_common.load_source_manifest()
    tasks_sha = hashlib.sha256((RUN_DIR / "TASKS.jsonl").read_bytes()).hexdigest()
    packets_sha = hashlib.sha256((RUN_DIR / "MEMORY_PACKETS.jsonl").read_bytes()).hexdigest()
    eval_common_sha = hashlib.sha256((PRIVATE_DIR / "eval_common.py").read_bytes()).hexdigest()
    eval_t1_sha = hashlib.sha256((PRIVATE_DIR / "hidden_test_t1.py").read_bytes()).hexdigest()
    eval_t2_sha = hashlib.sha256((PRIVATE_DIR / "hidden_test_t2.py").read_bytes()).hexdigest()

    all_passed = all(c["pass"] for c in checks)
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "isolation_mechanism": "macOS sandbox-exec (Seatbelt kernel profile)",
        "all_passed": all_passed,
        "expected_model": EXPECTED_MODEL,
        "expected_effort": EXPECTED_EFFORT,
        "max_wall_seconds": MAX_WALL_SECONDS,
        "max_tool_calls": MAX_TOOL_CALLS,
        "max_concurrency": MAX_CONCURRENCY,
        "billing_route": "Antigravity CLI (agy) Google AI Pro entitlement",
        "source_commit": source_manifest["source_commit"],
        "snapshot_tree_sha256": source_manifest["snapshot_tree_sha256"],
        "digests": {
            "TASKS.jsonl": tasks_sha,
            "MEMORY_PACKETS.jsonl": packets_sha,
            "private/eval_common.py": eval_common_sha,
            "private/hidden_test_t1.py": eval_t1_sha,
            "private/hidden_test_t2.py": eval_t2_sha,
        },
        "probes": checks,
    }
    (RUN_DIR / "ISOLATION_PREFLIGHT.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def build_worker_prompt(task: dict, packet: dict) -> str:
    common = (
        "You are an independent coding worker in a controlled engineering benchmark.\n"
        "Operational rules:\n"
        f"- Work ONLY inside the current repository directory. Run tests using `{VENV_PYTEST}`.\n"
        "- Do NOT invoke subagents, Oracle, reasoning-bank, memory scripts, or web search.\n"
        "- Do NOT commit changes to git; leave your final working tree edits clean and ready for diff capture.\n"
        "- Budget: maximum 50 tool calls and 15 minutes wall time.\n"
        "- Implement real, tested code changes satisfying all requirements below, then give a concise summary.\n\n"
    )
    if packet["text"]:
        return common + packet["text"] + "\n---\n\n" + task["task_text"]
    return common + task["task_text"]


def classify_tool_call(tool_name: str, params: dict) -> str:
    tn = (tool_name or "").lower()
    if tn in ("read_file", "view_file", "view_file_outline", "view_code_item"):
        return "READ"
    if tn in ("edit_file", "write_file", "write_to_file", "replace_file_content", "multi_replace_file_content"):
        return "EDIT"
    if tn in ("grep_search", "find_by_name", "list_dir"):
        return "SEARCH"
    if tn == "run_command":
        cmd = str(params.get("CommandLine") or params.get("command") or "").lower()
        if "pytest" in cmd or "unittest" in cmd:
            return "TEST"
        return "CMD"
    return "OTHER"


def run_worker_session(
    run_id: str,
    stage: str,
    task_id: str,
    arm: str,
    replicate: int,
    tasks_by_id: dict,
    packets_by_key: dict,
    results_file: Path,
) -> dict:
    # Fail closed on duplicate run_id
    existing_ids = {r["run_id"] for r in load_jsonl(results_file)}
    if run_id in existing_ids:
        raise RuntimeError(f"Duplicate run_id rejected: {run_id}")

    task = tasks_by_id[task_id]
    packet = packets_by_key[(task_id, arm)]
    prompt = build_worker_prompt(task, packet)

    worker_dir = WORK_PARENT / run_id
    if worker_dir.exists():
        shutil.rmtree(worker_dir)
    repo_dir = worker_dir / "repo"
    tree_sha = eval_common.materialize_base_snapshot(repo_dir, init_git=True)
    profile = build_seatbelt_profile(worker_dir)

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
        f"{MAX_WALL_SECONDS}s",
        f"-p={prompt}",
    ]

    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=str(repo_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    stdout_lines: list[str] = []
    init_model = None
    conv_id = None
    final_result = None
    tool_events: list[dict] = []
    seen_steps: set = set()
    killed_reason: str | None = None

    assert proc.stdout is not None
    while True:
        elapsed = time.monotonic() - t0
        if elapsed > MAX_WALL_SECONDS + 15:
            killed_reason = "hard_wall_timeout"
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            break
        ready, _, _ = select.select([proc.stdout], [], [], 1.0)
        if not ready:
            if proc.poll() is not None:
                break
            continue
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        stdout_lines.append(line)
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except Exception:
            continue
        etype = ev.get("event")
        if etype == "init":
            conv_id = ev.get("conversation_id")
            init_model = ev.get("init", {}).get("model")
            if init_model and init_model != EXPECTED_MODEL:
                killed_reason = f"unexpected_model:{init_model}"
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                break
        elif etype == "step_update":
            su = ev.get("step_update", {})
            if su.get("step_type") == "tool" and su.get("state") == "DONE":
                sidx = su.get("step_index")
                if sidx not in seen_steps:
                    seen_steps.add(sidx)
                    tname = su.get("tool_name")
                    tparams = (su.get("tool_info") or {}).get("parameters") or {}
                    tool_events.append({
                        "step_index": sidx,
                        "tool_name": tname,
                        "category": classify_tool_call(tname, tparams),
                        "duration_seconds": su.get("duration_seconds"),
                        "params_preview": str(tparams)[:240],
                    })
                    if len(tool_events) > MAX_TOOL_CALLS:
                        killed_reason = f"tool_call_limit_exceeded:{len(tool_events)}"
                        try:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        break
        elif etype == "result":
            final_result = ev.get("result")

    try:
        stderr_text = proc.stderr.read() if proc.stderr else ""
    except Exception:
        stderr_text = ""
    proc.wait()
    wall_s = round(time.monotonic() - t0, 2)

    trace_path = RUN_DIR / "traces" / f"{run_id}_{task_id}_{arm}.stream.jsonl"
    trace_path.write_text("".join(stdout_lines), encoding="utf-8")

    # Freeze candidate patch from isolated worker repo
    subprocess.run(["git", "add", "-N", "."], cwd=repo_dir, check=False)
    diff_proc = subprocess.run(["git", "diff"], cwd=repo_dir, capture_output=True, text=True)
    patch_text = diff_proc.stdout
    patch_path = RUN_DIR / "patches" / f"{run_id}_{task_id}_{arm}.patch"
    patch_path.write_text(patch_text, encoding="utf-8")

    # Clean up worker directory after capturing patch & trace
    shutil.rmtree(worker_dir, ignore_errors=True)

    # Independent evaluation on frozen patch (even if killed/timed out, check whether evaluable patch exists)
    if init_model and init_model != EXPECTED_MODEL:
        eval_res = {"accepted": False, "failure_reasons": [f"invalid_model:{init_model}"], "eval_duration_seconds": 0.0}
    else:
        eval_res = eval_common.evaluate_patch(task_id, patch_text, run_regressions=True)

    cat_counts = {"READ": 0, "EDIT": 0, "SEARCH": 0, "TEST": 0, "CMD": 0, "OTHER": 0}
    for te in tool_events:
        cat_counts[te["category"]] = cat_counts.get(te["category"], 0) + 1

    status_val = (final_result or {}).get("status", "KILLED" if killed_reason else "ERROR")
    record = {
        "run_id": run_id,
        "stage": stage,
        "task_id": task_id,
        "arm": arm,
        "replicate": replicate,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "conversation_id": conv_id,
        "requested_model": EXPECTED_MODEL,
        "effective_model": init_model,
        "requested_effort": EXPECTED_EFFORT,
        "source_tree_sha256": tree_sha,
        "task_sha256": task["task_sha256"],
        "memory_packet_sha256": packet["sha256"],
        "memory_packet_chars": packet["chars"],
        "exit_code": proc.returncode,
        "cli_status": status_val,
        "killed_reason": killed_reason,
        "wall_seconds": wall_s,
        "cli_duration_seconds": (final_result or {}).get("duration_seconds"),
        "num_turns": (final_result or {}).get("num_turns"),
        "tool_calls": len(tool_events),
        "tool_category_counts": cat_counts,
        "usage": (final_result or {}).get("usage") or {},
        "has_evaluable_patch": bool(patch_text.strip()),
        "patch_file": str(patch_path.relative_to(REPO)),
        "trace_file": str(trace_path.relative_to(REPO)),
        "stderr_preview": stderr_text.strip()[:300],
        "evaluation": eval_res,
    }

    with _WRITE_LOCK:
        with results_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

    print(
        f"[{run_id}] {stage} {task_id}/{arm} rep={replicate} | status={status_val} "
        f"| tools={len(tool_events)} | wall={wall_s}s | patch_bytes={len(patch_text)} "
        f"| accepted={eval_res.get('accepted')} | reasons={eval_res.get('failure_reasons')}",
        flush=True,
    )
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight", help="Run Seatbelt isolation preflight and write ISOLATION_PREFLIGHT.json")

    run_p = sub.add_parser("run", help="Run a batch of worker specs from JSON")
    run_p.add_argument("--stage", required=True, choices=["STAGE_A", "STAGE_B"])
    run_p.add_argument("--spec-json", required=True, help="JSON list of {run_id, task_id, arm, replicate}")
    run_p.add_argument("--max-workers", type=int, default=MAX_CONCURRENCY)

    args = p.parse_args()
    if args.cmd == "preflight":
        rep = run_isolation_preflight()
        print(json.dumps(rep, indent=2))
        sys.exit(0 if rep["all_passed"] else 1)

    # Verify preflight passed before any worker dispatch
    pf_path = RUN_DIR / "ISOLATION_PREFLIGHT.json"
    if not pf_path.exists():
        raise SystemExit("BLOCKED: ISOLATION_PREFLIGHT.json missing; run preflight first.")
    pf = json.loads(pf_path.read_text(encoding="utf-8"))
    if not pf.get("all_passed"):
        raise SystemExit("BLOCKED: ISOLATION_PREFLIGHT.json did not pass.")

    specs = json.loads(args.spec_json)
    tasks_by_id = {t["task_id"]: t for t in load_jsonl(RUN_DIR / "TASKS.jsonl")}
    packets_by_key = {(m["task_id"], m["arm"]): m for m in load_jsonl(RUN_DIR / "MEMORY_PACKETS.jsonl")}
    results_file = RUN_DIR / ("CALIBRATION_RESULTS.jsonl" if args.stage == "STAGE_A" else "EXPERIMENT_RESULTS.jsonl")

    workers = max(1, min(int(args.max_workers), MAX_CONCURRENCY))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [
            ex.submit(
                run_worker_session,
                s["run_id"],
                args.stage,
                s["task_id"],
                s["arm"],
                int(s["replicate"]),
                tasks_by_id,
                packets_by_key,
                results_file,
            )
            for s in specs
        ]
        for fut in futs:
            fut.result()


if __name__ == "__main__":
    main()
