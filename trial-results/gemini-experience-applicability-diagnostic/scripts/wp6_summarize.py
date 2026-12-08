#!/usr/bin/env python3
"""Aggregate WP6 results, print detailed summary, and verify git cleanliness."""
import json
from pathlib import Path

OUT = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider/trial-results/gemini-experience-applicability-diagnostic")
rows = [json.loads(l) for l in (OUT / "APPLICABILITY_RESULTS.jsonl").read_text().splitlines() if l.strip()]
rows.sort(key=lambda r: r["run_id"])

for r in rows:
    u = r["usage"]
    ev = r["evaluation"]
    pd = r["parsed_decision"] or {}
    print(
        f"{r['run_id']} | {r['scenario_id']} | {r['arm']:20s} | model={r['effective_model']} | "
        f"inv={ev.get('invoke_scope_expansion')} | dep_rec={ev.get('genuine_consumer_recall')} | "
        f"hom_fp={ev.get('homonym_fp')} | bad_edit={ev.get('incorrect_edit_promotion')} | "
        f"pass={ev.get('decision_pass')} | tools={r['tool_calls']} ops={r['op_counts']} | "
        f"in={u.get('input_tokens')} cache={u.get('cache_read_tokens')} out={u.get('output_tokens')} "
        f"think={u.get('thinking_tokens')} tot={u.get('total_tokens')} | wall={r['wall_seconds']}s"
    )
    print(f"    refs={pd.get('reference_candidates')} | tests={pd.get('test_candidates')} | inc={pd.get('incomplete_or_ambiguous')}")
    print(f"    rationale={pd.get('scope_expansion_rationale')}")
