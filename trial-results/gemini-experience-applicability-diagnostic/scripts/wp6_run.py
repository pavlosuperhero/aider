#!/usr/bin/env python3
"""WP6 runner: Execute up to 3 concurrent Gemini 4 Hydrogen Medium sessions and evaluate deterministically."""
import concurrent.futures
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OUT = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"
PRIV = Path(__file__).resolve().parent.parent
TRACES = Path(__file__).resolve().parent.parent / "traces"
TRACES.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wp6_evaluator  # noqa: E402


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def extract_json_object(text: str) -> dict | None:
    text = text.strip()
    # Strip markdown fences if present
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    # Fallback: find outermost { ... }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except Exception:
            return None
    return None


def classify_tool_op(tool_name: str, params: dict) -> str:
    tn = (tool_name or "").lower()
    if tn in ("grep_search", "find_by_name", "list_dir"):
        return "LOCATE"
    if tn in ("read_file", "view_file"):
        return "UNDERSTAND"
    if tn == "run_command":
        cmd = str(params.get("CommandLine", "")).lower()
        if any(k in cmd for k in ("grep", "rg ", "find ", "ls ")):
            return "LOCATE"
        if any(k in cmd for k in ("pytest", "python")):
            return "VERIFY"
        return "UNDERSTAND"
    return "OTHER"


def run_single(run_cfg: dict, tasks_by_id: dict, variants_by_arm: dict, oracle: dict) -> dict:
    run_id = run_cfg["run_id"]
    scen_id = run_cfg["scenario_id"]
    arm = run_cfg["arm"]

    task = tasks_by_id[scen_id]
    variant = variants_by_arm[arm]

    op_guard = (
        "Operational constraint: Do NOT call Oracle, reasoning-bank, memory scripts, web search, or subagents. "
        "Do NOT write or edit any files. Inspect the repository directly with read/grep tools (aim for <= 12 tool calls) "
        "and return ONLY the single valid JSON object requested.\n\n"
    )
    if variant["text"]:
        prompt = op_guard + variant["text"] + "\n" + task["task_text"]
    else:
        prompt = op_guard + task["task_text"]

    t0 = time.monotonic()
    proc = subprocess.run(
        [
            "agy",
            "--model", "gemini-4-hydrogen-medium",
            "--effort", "medium",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--dangerously-skip-permissions",
            "--print-timeout", "300s",
            f"-p={prompt}",
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
    )
    wall_s = round(time.monotonic() - t0, 2)
    trace_path = TRACES / f"{run_id}_{scen_id}_{arm}.stream.jsonl"
    trace_path.write_text(proc.stdout)

    init_model = None
    conv_id = None
    final_result = None
    tool_events = []
    seen_steps = set()

    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        etype = ev.get("event")
        if etype == "init":
            conv_id = ev.get("conversation_id")
            init_model = ev.get("init", {}).get("model")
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
                        "op_class": classify_tool_op(tname, tparams),
                        "duration_seconds": su.get("duration_seconds"),
                        "params_preview": str(tparams)[:200],
                    })
        elif etype == "result":
            final_result = ev.get("result")

    response_text = (final_result or {}).get("response", "")
    usage = (final_result or {}).get("usage") or {}
    parsed = extract_json_object(response_text)
    if parsed is not None:
        eval_res = wp6_evaluator.evaluate_decision(oracle, scen_id, parsed)
    else:
        eval_res = {
            "scenario_id": scen_id,
            "applicability_label": oracle["scenarios"][scen_id]["applicability_label"],
            "decision_pass": False,
            "failure_reasons": ["unparseable_json_response"],
        }

    op_counts = {"LOCATE": 0, "UNDERSTAND": 0, "REDISCOVER": 0, "VERIFY": 0, "OTHER": 0}
    for te in tool_events:
        op_counts[te["op_class"]] = op_counts.get(te["op_class"], 0) + 1

    # Check git cleanliness (zero source writes)
    git_dirty = subprocess.run(["git", "diff", "--name-only"], cwd=str(REPO), capture_output=True, text=True).stdout.strip()

    record = {
        "run_id": run_id,
        "scenario_id": scen_id,
        "arm": arm,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "conversation_id": conv_id,
        "effective_model": init_model,
        "requested_model": "gemini-4-hydrogen-medium",
        "requested_effort": "medium",
        "exit_code": proc.returncode,
        "status": (final_result or {}).get("status", "ERROR"),
        "wall_seconds": wall_s,
        "cli_duration_seconds": (final_result or {}).get("duration_seconds"),
        "num_turns": (final_result or {}).get("num_turns"),
        "tool_calls": len(tool_events),
        "op_counts": op_counts,
        "usage": usage,
        "memory_variant_bytes": variant["bytes"],
        "memory_variant_sha256": variant["sha256"],
        "task_sha256": task["task_sha256"],
        "permission_boundary_violation": bool(git_dirty),
        "trace_file": str(trace_path.relative_to(REPO)),
        "parsed_decision": parsed,
        "evaluation": eval_res,
    }
    print(f"[{run_id}] {scen_id} / {arm} | status={record['status']} | tools={len(tool_events)} | "
          f"wall={wall_s}s | invoke={eval_res.get('invoke_scope_expansion')} | "
          f"edit={parsed.get('edit_candidates') if parsed else None} | pass={eval_res.get('decision_pass')} | "
          f"reasons={eval_res.get('failure_reasons')}", flush=True)
    return record


def main():
    oracle = json.loads((PRIV / "DECISION_ORACLE.json").read_text())
    tasks_by_id = {t["scenario_id"]: t for t in load_jsonl(OUT / "MATCHED_TASKS.jsonl")}
    variants_by_arm = {v["arm"]: v for v in load_jsonl(OUT / "MEMORY_VARIANTS.jsonl")}

    runs = oracle["predeclared_execution_order"]
    # Optional batch arg: batch1 (WP6-01..03) or batch2 (WP6-04..06) or all
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode == "batch1":
        runs = runs[:3]
    elif mode == "batch2":
        runs = runs[3:]

    # Max 3 concurrent Hydrogen workers per orchestration rules
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(run_single, cfg, tasks_by_id, variants_by_arm, oracle) for cfg in runs]
        for fut in futs:
            res = fut.result()
            results.append(res)
            with (OUT / "APPLICABILITY_RESULTS.jsonl").open("a") as f:
                f.write(json.dumps(res) + "\n")

    print(f"Batch {mode} completed: {len(results)} runs persisted.")


if __name__ == "__main__":
    main()
