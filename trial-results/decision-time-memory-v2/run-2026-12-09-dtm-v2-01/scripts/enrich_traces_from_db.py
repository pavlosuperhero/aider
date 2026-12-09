#!/usr/bin/env python3
"""Enrich sanitized trace JSON files with exact tool-call arguments from agy local conversation DBs (read-only)."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_ID = "run-2026-12-09-dtm-v2-01"
RUN_DIR = REPO / "trial-results" / "decision-time-memory-v2" / RUN_ID
CONV_DIR = Path.home() / ".gemini" / "antigravity-cli" / "conversations"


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
        if cmd.startswith(("rg ", "grep ", "find ", "ls ", "git log", "git diff", "git status")):
            return "SEARCH"
        return "CMD"
    return "OTHER"


def extract_json_arg_from_payload(payload: bytes | str) -> dict[str, Any]:
    s = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else str(payload)
    # Find JSON object representing tool arguments (starts with {" and contains known keys)
    for m in re.finditer(r'\{(?:"(?:CommandLine|Path|StartLine|EndLine|Target|Edits|Content|Query|SearchPath|DirectoryPath|Pattern|toolSummary)")', s):
        start = m.start()
        # Scan balanced braces
        depth = 0
        in_str = False
        esc = False
        for i in range(start, min(len(s), start + 8000)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = s[start : i + 1]
                        try:
                            obj = json.loads(cand)
                            if isinstance(obj, dict):
                                return obj
                        except json.JSONDecodeError:
                            break
                        break
    return {}


def sanitize_args(args: dict[str, Any], slot_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    prefix = f"/private/tmp/daedal-dtm-v2-workers/{slot_id}/"
    for k, v in args.items():
        if k in ("Content", "Replacement", "Target", "Edits"):
            if isinstance(v, list):
                out[k] = f"edits(count={len(v)})"
            elif isinstance(v, str):
                out[k] = f"text(len={len(v)})"
            continue
        if isinstance(v, str):
            v = v.replace(prefix, "")
            out[k] = v[:240] + ("..." if len(v) > 240 else "")
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
    return out


def enrich_slot(slot_id: str) -> int:
    rec_path = RUN_DIR / "receipts" / f"{slot_id}.json"
    tr_path = RUN_DIR / "traces" / f"{slot_id}.json"
    if not rec_path.exists() or not tr_path.exists():
        return 0
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    tr = json.loads(tr_path.read_text(encoding="utf-8"))
    conv_id = rec.get("conversation_id")
    if not conv_id:
        return 0
    db_path = CONV_DIR / f"{conv_id}.db"
    if not db_path.exists():
        return 0

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    step_args: dict[int, dict[str, Any]] = {}
    for idx, payload in con.execute("SELECT idx, step_payload FROM steps ORDER BY idx"):
        if payload:
            parsed = extract_json_arg_from_payload(payload)
            if parsed:
                step_args[idx] = sanitize_args(parsed, slot_id)
    con.close()

    enriched = 0
    for key in ("turn1_actions", "turn2_actions"):
        for act in tr.get(key, []):
            sidx = act.get("step_index")
            if sidx in step_args:
                act["args"] = step_args[sidx]
                act["category"] = classify_tool_action(act.get("tool_name", ""), act["args"])
                enriched += 1

    tr_path.write_text(json.dumps(tr, indent=2) + "\n", encoding="utf-8")
    return enriched


def main() -> None:
    slot_ids = sys.argv[1:] if len(sys.argv) > 1 else [p.stem for p in sorted((RUN_DIR / "traces").glob("*.json"))]
    for sid in slot_ids:
        n = enrich_slot(sid)
        print(f"Enriched {sid}: {n} actions populated")


if __name__ == "__main__":
    main()
