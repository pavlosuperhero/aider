#!/usr/bin/env python3
"""WP1 (T01-T04): Deterministic extraction and classification of Haiku GOLD triplet traces."""
import json
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
TRIPLET = REPO / "trial-results" / "gold-memory-context-2026-12-04-triplet" / "artifacts"
OUT = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"


def parse_trace(arm: str, path: Path):
    events = []
    tool_calls = []
    tool_results = {}
    final_usage = None
    model_seen = set()
    first_edit_idx = None

    with path.open() as f:
        for line_no, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw:
                continue
            obj = json.loads(raw)
            etype = obj.get("type")
            if etype == "system" and obj.get("subtype") == "init":
                if obj.get("model"):
                    model_seen.add(obj["model"])
            if etype == "assistant":
                msg = obj.get("message", {})
                if msg.get("model"):
                    model_seen.add(msg["model"])
                for block in msg.get("content", []):
                    if block.get("type") == "tool_use":
                        tid = block.get("id")
                        name = block.get("name")
                        inp = block.get("input", {})
                        tool_calls.append({
                            "arm": arm,
                            "seq": len(tool_calls) + 1,
                            "line_no": line_no,
                            "tool_use_id": tid,
                            "tool_name": name,
                            "input": inp,
                        })
                        if name in ("Edit", "Write", "MultiEdit") and first_edit_idx is None:
                            first_edit_idx = len(tool_calls)
            elif etype == "user":
                msg = obj.get("message", {})
                for block in msg.get("content", []):
                    if block.get("type") == "tool_result":
                        tid = block.get("tool_use_id")
                        content = block.get("content")
                        if isinstance(content, list):
                            text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
                        else:
                            text = str(content or "")
                        tool_results[tid] = {
                            "is_error": block.get("is_error", False),
                            "preview": text[:400],
                            "full_len": len(text),
                            "full_text": text,
                        }
            elif etype == "result":
                final_usage = {
                    "subtype": obj.get("subtype"),
                    "is_error": obj.get("is_error"),
                    "duration_ms": obj.get("duration_ms"),
                    "duration_api_ms": obj.get("duration_api_ms"),
                    "num_turns": obj.get("num_turns"),
                    "total_cost_usd": obj.get("total_cost_usd"),
                    "usage": obj.get("usage"),
                    "modelUsage": obj.get("modelUsage"),
                    "result_preview": (obj.get("result") or "")[:600],
                }
    return {
        "arm": arm,
        "models_seen": sorted(model_seen),
        "num_tool_calls": len(tool_calls),
        "first_edit_seq": first_edit_idx,
        "tool_calls": tool_calls,
        "tool_results": tool_results,
        "final_result": final_usage,
    }


for arm in ["A", "B", "C"]:
    data = parse_trace(arm, TRIPLET / f"{arm}.first.jsonl")
    print(f"=== ARM {arm} | models={data['models_seen']} | tools={data['num_tool_calls']} | first_edit_seq={data['first_edit_seq']} ===")
    if data["final_result"]:
        fr = data["final_result"]
        u = fr.get("usage") or {}
        print(f"  duration_ms={fr.get('duration_ms')} turns={fr.get('num_turns')} cost={fr.get('total_cost_usd')} usage={u}")
    for tc in data["tool_calls"]:
        inp = tc["input"]
        # compact target summary
        target = inp.get("file_path") or inp.get("path") or inp.get("pattern") or inp.get("command") or str(inp)[:120]
        if len(str(target)) > 140:
            target = str(target)[:140] + "..."
        res = data["tool_results"].get(tc["tool_use_id"], {})
        print(f"  #{tc['seq']:02d} (L{tc['line_no']}) {tc['tool_name']:10s} | err={res.get('is_error')} | len={res.get('full_len')} | {target}")
    print()
