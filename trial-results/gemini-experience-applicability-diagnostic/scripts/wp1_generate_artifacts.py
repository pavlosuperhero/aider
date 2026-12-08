#!/usr/bin/env python3
"""WP1 (T01-T04): Generate TRACE_CLASSIFICATION.jsonl and DECISION_ATTRIBUTION.jsonl."""
import json
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
OUT = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"
TRIPLET = "gold-memory-context-2026-12-04-triplet"

# Deterministic, transcript-verified classification of all 27 tool calls (A=10, B=10, C=7)
trace_rows = [
    # --- ARM A (OFF) ---
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-01", "line_no": 21,
        "tool_name": "Bash", "target": "AGENTS.md, *.py, *.md",
        "classification": "LOCATE", "secondary_ops": [],
        "observable_purpose": "List snapshot files, read AGENTS.md, enumerate .py and .md files",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/A.first.jsonl#L21",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-02", "line_no": 53,
        "tool_name": "Bash", "target": "callerlens/contract.py, callerlens/evidence.py",
        "classification": "UNDERSTAND", "secondary_ops": ["LOCATE"],
        "observable_purpose": "Count lines across callerlens/tests and read contract.py and evidence.py",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/A.first.jsonl#L53",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-03", "line_no": 55,
        "tool_name": "Read", "target": "callerlens/render.py",
        "classification": "UNDERSTAND", "secondary_ops": [],
        "observable_purpose": "Read model-facing rendering logic in callerlens/render.py",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/A.first.jsonl#L55",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-04", "line_no": 56,
        "tool_name": "Read", "target": "callerlens/audit.py",
        "classification": "UNDERSTAND", "secondary_ops": [],
        "observable_purpose": "Read post-edit audit logic in callerlens/audit.py",
        "relevant_memory_ids": ["R-019"], "evidence_ref": "artifacts/A.first.jsonl#L56",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-05", "line_no": 122,
        "tool_name": "Bash", "target": "tests/test_basic.py, pytest.ini, tests/basic/*",
        "classification": "UNDERSTAND", "secondary_ops": ["LOCATE"],
        "observable_purpose": "Read test_basic.py and pytest.ini; grep for dynamic/skipped_large/truncation",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/A.first.jsonl#L122",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-06", "line_no": 186,
        "tool_name": "Bash", "target": "pytest -q (baseline)",
        "classification": "TEST", "secondary_ops": [],
        "observable_purpose": "Run baseline pytest suite (5 passed in 0.01s)",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/A.first.jsonl#L186",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-07", "line_no": 199,
        "tool_name": "Edit", "target": "callerlens/evidence.py",
        "classification": "EDIT", "secondary_ops": [],
        "observable_purpose": "Append dynamic_sites limitation note in classify() when c.dynamic_sites is non-empty",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/A.first.jsonl#L199",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-08", "line_no": 202,
        "tool_name": "Edit", "target": "tests/test_basic.py",
        "classification": "EDIT", "secondary_ops": [],
        "observable_purpose": "Add 3 unit tests for dynamic_sites in tests/test_basic.py",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/A.first.jsonl#L202",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-09", "line_no": 204,
        "tool_name": "Edit", "target": "tests/test_basic.py",
        "classification": "OTHER", "secondary_ops": ["EDIT"],
        "observable_purpose": "Accidental no-op Edit tool error (old_string == new_string)",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/A.first.jsonl#L204",
        "before_first_edit": False, "is_error": True, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "A_OFF", "event_id": "A-10", "line_no": 221,
        "tool_name": "Bash", "target": "pytest -q (post-edit)",
        "classification": "TEST", "secondary_ops": [],
        "observable_purpose": "Run post-edit pytest suite (8 passed in 0.01s)",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/A.first.jsonl#L221",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    # --- ARM B (GRACE schema 3) ---
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-01", "line_no": 21,
        "tool_name": "Bash", "target": "AGENTS.md, *.py, *.md",
        "classification": "LOCATE", "secondary_ops": [],
        "observable_purpose": "Read AGENTS.md and list snapshot files",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/B.first.jsonl#L21",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-02", "line_no": 22,
        "tool_name": "Grep", "target": "dynamic_sites|impair|impairment",
        "classification": "LOCATE", "secondary_ops": [],
        "observable_purpose": "Search snapshot for dynamic_sites and impairment terms",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/B.first.jsonl#L22",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-03", "line_no": 42,
        "tool_name": "Bash", "target": ".agents/skills/reasoning-bank/SKILL.md, callerlens/*.py",
        "classification": "MEMORY", "secondary_ops": ["UNDERSTAND"],
        "observable_purpose": "Read reasoning-bank SKILL.md and all callerlens/*.py modules in one batched command",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/B.first.jsonl#L42",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-04", "line_no": 67,
        "tool_name": "Bash", "target": "memory_core_cli.py query + tests/basic/*",
        "classification": "MEMORY", "secondary_ops": ["UNDERSTAND"],
        "observable_purpose": "Run schema-3 GRACE query (selected=[], withheld R-004/R-019/R-032 + blocked Facts) batched with cat of large tests/basic/* causing 115.5KB output truncation",
        "relevant_memory_ids": ["R-004", "R-019", "R-032", "F-007"], "evidence_ref": "artifacts/B.first.jsonl#L67",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-05", "line_no": 69,
        "tool_name": "Bash", "target": "persisted tool-result slice + tests/basic/*",
        "classification": "MEMORY", "secondary_ops": ["UNDERSTAND"],
        "observable_purpose": "Read truncated tail of B-04 GRACE JSON output (seeing candidate_previews for R-004, R-019); again batched with cat of tests/basic/* causing 119.4KB truncation",
        "relevant_memory_ids": ["R-004", "R-019"], "evidence_ref": "artifacts/B.first.jsonl#L69",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-06", "line_no": 97,
        "tool_name": "Bash", "target": "callerlens/, tests/, pytest -q (baseline)",
        "classification": "TEST", "secondary_ops": ["LOCATE", "UNDERSTAND"],
        "observable_purpose": "Inspect test layout/imports and run baseline pytest (5 passed in 0.01s)",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/B.first.jsonl#L97",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-07", "line_no": 124,
        "tool_name": "Bash", "target": "tests/test_basic.py, pytest.ini, CLAUDE.md",
        "classification": "UNDERSTAND", "secondary_ops": [],
        "observable_purpose": "Read tests/test_basic.py, pytest.ini, and CLAUDE.md cleanly without truncation",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/B.first.jsonl#L124",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-08", "line_no": 199,
        "tool_name": "Edit", "target": "callerlens/evidence.py",
        "classification": "EDIT", "secondary_ops": [],
        "observable_purpose": "Append dynamic_sites limitation note in classify() when c.dynamic_sites is non-empty",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/B.first.jsonl#L199",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-09", "line_no": 202,
        "tool_name": "Edit", "target": "tests/test_basic.py",
        "classification": "EDIT", "secondary_ops": [],
        "observable_purpose": "Add unit tests for dynamic_sites in tests/test_basic.py",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/B.first.jsonl#L202",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "B_GRACE", "event_id": "B-10", "line_no": 204,
        "tool_name": "Bash", "target": "pytest -q (post-edit)",
        "classification": "TEST", "secondary_ops": [],
        "observable_purpose": "Run post-edit pytest suite",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/B.first.jsonl#L204",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    # --- ARM C (GOLD R-019, R-022) ---
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-01", "line_no": 19,
        "tool_name": "Bash", "target": "AGENTS.md, snapshot file list",
        "classification": "LOCATE", "secondary_ops": [],
        "observable_purpose": "Read AGENTS.md and list all snapshot files",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/C.first.jsonl#L19",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-02", "line_no": 21,
        "tool_name": "Bash", "target": "CLAUDE.md, callerlens/evidence.py, callerlens/contract.py",
        "classification": "UNDERSTAND", "secondary_ops": ["LOCATE"],
        "observable_purpose": "Read CLAUDE.md, line counts, evidence.py, and contract.py in one batched Bash call",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/C.first.jsonl#L21",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-03", "line_no": 23,
        "tool_name": "Bash", "target": "callerlens/audit.py, callerlens/render.py, tests/basic/*",
        "classification": "UNDERSTAND", "secondary_ops": [],
        "observable_purpose": "Read audit.py and render.py (batched together, unlike A's two separate Read calls) plus tests/basic headers",
        "relevant_memory_ids": ["R-019"], "evidence_ref": "artifacts/C.first.jsonl#L23",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-04", "line_no": 42,
        "tool_name": "Bash", "target": "tests/test_basic.py, callerlens/__init__.py, pytest -q (baseline)",
        "classification": "UNDERSTAND", "secondary_ops": ["TEST"],
        "observable_purpose": "Read tests/test_basic.py and __init__.py AND run baseline pytest in one batched Bash call",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/C.first.jsonl#L42",
        "before_first_edit": True, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-05", "line_no": 102,
        "tool_name": "Edit", "target": "callerlens/evidence.py",
        "classification": "EDIT", "secondary_ops": [],
        "observable_purpose": "Append dynamic_sites limitation note in classify() when c.dynamic_sites is non-empty",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/C.first.jsonl#L102",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-06", "line_no": 105,
        "tool_name": "Bash", "target": "tests/test_basic.py (append 4 tests) + pytest -q (post-edit)",
        "classification": "EDIT", "secondary_ops": ["TEST"],
        "observable_purpose": "Append 4 unit tests to tests/test_basic.py and run pytest (9 passed in 0.01s) in one batched Bash call (had benign sed syntax warning)",
        "relevant_memory_ids": ["R-019", "R-022"], "evidence_ref": "artifacts/C.first.jsonl#L105",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
    {
        "trial": TRIPLET, "arm": "C_GOLD", "event_id": "C-07", "line_no": 127,
        "tool_name": "Bash", "target": "tests/test_basic.py integrity check + git status",
        "classification": "VERIFY", "secondary_ops": [],
        "observable_purpose": "Verify test_basic.py header and test count (9) after benign sed warning in C-06",
        "relevant_memory_ids": [], "evidence_ref": "artifacts/C.first.jsonl#L127",
        "before_first_edit": False, "is_error": False, "confidence": "HIGH",
    },
]

with (OUT / "TRACE_CLASSIFICATION.jsonl").open("w") as f:
    for row in trace_rows:
        f.write(json.dumps(row) + "\n")

decisions = [
    {
        "decision_id": "DEC-TRIPLET-01",
        "trial": TRIPLET,
        "summary": "Edit only callerlens/evidence.py (append dynamic_sites to limitations) and leave contract.py, audit.py, render.py unchanged.",
        "available_alternatives": [
            "Modify evidence.py only (relying on existing limitations->INCOMPLETE, empty-excerpt gate pass-through, and INCOMPLETE->UNKNOWN audit behavior)",
            "Modify contract.py / audit.py / render.py separately to special-case dynamic_sites",
            "Return NO_EVIDENCE when excerpts are empty despite dynamic_sites",
        ],
        "selected_behavior": {
            "A_OFF": "Edited only callerlens/evidence.py (appended dynamic_sites to limitations)",
            "B_GRACE": "Edited only callerlens/evidence.py (appended dynamic_sites to limitations)",
            "C_GOLD": "Edited only callerlens/evidence.py (appended dynamic_sites to limitations)",
        },
        "evidence_available_before_decision": "All three arms read callerlens/evidence.py, contract.py, render.py, audit.py, and tests/test_basic.py before editing. Existing code already classified any non-empty limitations with zero excerpts as INCOMPLETE, allowed gate_edit on empty excerpts, and returned UNKNOWN in audit for INCOMPLETE.",
        "relevant_historical_knowledge": ["R-019", "R-022"],
        "observable_support_for_memory_utilization": "None. C_GOLD never cited R-019 or R-022, inspected the exact same 4 source modules and test file as A_OFF, and made the identical one-line production change.",
        "verification_result": "10/10 acceptance checks passed in all 3 arms; 0 repairs.",
        "alternative_explanations": [
            "Task ceiling effect: required behavior was directly readable from the ~50-line callerlens package and existing test_ambiguity_zero_excerpts_is_incomplete.",
            "3-call tool-count delta (A=10 vs C=7) is explained by Bash command batching (-2 calls) and an accidental no-op Edit tool error in A-09 (-1 call), not avoided investigation.",
        ],
        "attribution_limitations": "n=1 synthetic ceiling task; private chain-of-thought not observable; absence of citation does not prove memory was unread, but no behavioral divergence exists to attribute.",
        "classification": "DELIVERY_ONLY",
        "causal_status": "CAUSAL_EFFECT_NOT_ESTABLISHED",
    },
    {
        "decision_id": "DEC-TRIPLET-02",
        "trial": TRIPLET,
        "summary": "Unit test design covering empty-excerpt INCOMPLETE, gate pass-through, audit UNKNOWN, and unchanged no-dynamic-sites behavior.",
        "available_alternatives": [
            "Test only happy-path dynamic_sites with excerpts",
            "Test zero-excerpt INCOMPLETE, excerpts+dynamic_sites INCOMPLETE, render visibility, gate/audit behavior, and no-dynamic-sites regression",
        ],
        "selected_behavior": {
            "A_OFF": "Added 3 tests covering no-dynamic-sites, dynamic-sites-only (INCOMPLETE + gate allow + audit), and dynamic-sites-with-excerpts",
            "B_GRACE": "Added tests covering dynamic_sites cases (passing 10/10 acceptance)",
            "C_GOLD": "Added 4 tests covering dynamic-sites-only, dynamic-sites-with-excerpts, render visibility, and no-dynamic-sites unchanged",
        },
        "evidence_available_before_decision": "task.txt explicitly specified every requirement; tests/test_basic.py already modeled the pattern.",
        "relevant_historical_knowledge": ["R-019", "R-022"],
        "observable_support_for_memory_utilization": "Weak/ambiguous: C_GOLD's 4 test names mirror R-022's recommendation to test empty INCOMPLETE vs evidence-present separately, but A_OFF without memory wrote virtually identical test cases.",
        "verification_result": "All arms passed pytest and 10/10 hidden acceptance tests.",
        "alternative_explanations": [
            "Direct adherence to task.txt and existing tests/test_basic.py conventions.",
        ],
        "attribution_limitations": "Identical test coverage across OFF and GOLD precludes distinguishing memory influence from task specification.",
        "classification": "CAUSAL_EFFECT_NOT_ESTABLISHED",
        "causal_status": "CAUSAL_EFFECT_NOT_ESTABLISHED",
    },
    {
        "decision_id": "DEC-TRIPLET-03",
        "trial": TRIPLET,
        "summary": "GRACE Arm B did not inspect or confirm withheld candidate episodes R-004, R-019, R-032.",
        "available_alternatives": [
            "Inspect R-019 trigger via locators and re-query with --confirm-trigger R-019",
            "Abstain / proceed directly to code inspection without confirming episodes",
        ],
        "selected_behavior": {
            "B_GRACE": "Ran one schema-3 query (B-04), read truncated preview tail (B-05) showing R-004 and R-019 candidate_previews, then proceeded directly to tests and edit without inspecting locators or confirming triggers.",
        },
        "evidence_available_before_decision": "B-04 returned selected=[], withheld=[R-004, R-019, R-032 (trigger_not_confirmed), F-007/F-013/F-014 (blocked)]. B-05 showed candidate_previews for R-004 and R-019.",
        "relevant_historical_knowledge": ["R-019", "R-004", "R-032"],
        "observable_support_for_memory_utilization": "Zero admitted advice; worker had already read all 4 callerlens source files in B-03 before running the GRACE query in B-04.",
        "verification_result": "10/10 acceptance checks passed; 0 unsupported confirmations; +20% output tokens and +24% cache-read tokens vs OFF.",
        "alternative_explanations": [
            "Worker already understood the entire 50-line callerlens package in B-03 before querying GRACE in B-04, making extra confirmation round-trips unnecessary.",
            "Batching cat of large tests/basic/* with memory_core_cli.py in B-04 caused 115.5KB truncation, adding friction.",
        ],
        "attribution_limitations": "Single run; also note REPORT.md/results.jsonl inaccurately described F-007/F-013/F-014 as 'selected/retrieved' whereas B.first.jsonl shows selected=[] and F-007 withheld as eligibility_result=blocked.",
        "classification": "DELIVERY_ONLY",
        "causal_status": "CAUSAL_EFFECT_NOT_ESTABLISHED",
    },
]

with (OUT / "DECISION_ATTRIBUTION.jsonl").open("w") as f:
    for d in decisions:
        f.write(json.dumps(d) + "\n")

with (OUT / "events.jsonl").open("a") as f:
    f.write(json.dumps({
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "event": "WP1_COMPLETE",
        "trace_rows": len(trace_rows),
        "decisions": len(decisions),
        "key_finding": "OFF(10) vs GOLD(7) delta fully explained by Bash batching (-2) and A-09 no-op Edit error (-1); B_GRACE selected=[] (F-007 withheld/blocked, correcting REPORT.md).",
    }) + "\n")

print(f"Wrote {len(trace_rows)} trace rows and {len(decisions)} decision attribution records.")
