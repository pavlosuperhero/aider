#!/usr/bin/env python3
"""WP3 (T07): Controlled source-availability and cross-repository portability matrix."""
import hashlib
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SKILL_SCRIPTS = Path("/Users/Pavlo_Fabuliak/.gemini/config/skills/reasoning-bank/scripts")
sys.path.insert(0, str(SKILL_SCRIPTS))

from memory_core import engine, store as mc_store

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
OUT = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"
STORE_PATH = REPO / "memory" / "store.jsonl"

tstore = mc_store.TransactionalMemoryStore(STORE_PATH, storage_mode="derived")
index = tstore.build_index(source_root=REPO)

# Select R-019 (has local source with sha256: docs/research/experience-bootstrap/proposal-context.md)
TARGET_ID = "R-019"
rec = index.by_id[TARGET_ID]
src_rel = "docs/research/experience-bootstrap/proposal-context.md"
orig_sha = mc_store.compute_file_sha256(REPO / src_rel)
print(f"Target episode: {TARGET_ID} | local source: {src_rel} | sha256: {orig_sha}")

QUERY = "Changing zero-excerpt caller status or audit eligibility for INCOMPLETE vs NO_EVIDENCE"

def eval_condition(cond_id: str, label: str, state: engine.WorktreeState,
                   provenance_valid: str, current_freshness: str, target_applicability: str,
                   runtime_notes: str):
    res = index.query(
        QUERY,
        symbols=["INCOMPLETE", "NO_EVIDENCE"],
        state=state,
        mode="current_evidence",
        max_records=3,
        max_chars=1800,
        response_schema=2,
    )
    payload = engine.asdict(res)
    admitted = any(
        (x[0]["id"] if isinstance(x, (list, tuple)) else x.get("id")) == TARGET_ID
        for x in payload.get("applicable_advice", [])
    )
    withheld_entry = next((w for w in payload.get("withheld", []) if w.get("record_id") == TARGET_ID), None)
    row = {
        "condition": cond_id,
        "label": label,
        "episode_id": TARGET_ID,
        "historical_provenance_validity": provenance_valid,
        "current_source_freshness": current_freshness,
        "target_applicability": target_applicability,
        "runtime_eligibility": withheld_entry["eligibility_result"] if withheld_entry else ("admitted_historical_only" if admitted else "not_evaluated"),
        "runtime_applicability": withheld_entry["applicability_result"] if withheld_entry else ("applicable_advice" if admitted else "not_evaluated"),
        "admitted": admitted,
        "abstention_reason": withheld_entry["reason"] if withheld_entry else None,
        "runtime_notes": runtime_notes,
    }
    print(f"  [{cond_id}] {label}: admitted={admitted} | elig={row['runtime_eligibility']} | reason={row['abstention_reason']}")
    return row

# Build baseline hashes for all repo sources
all_paths = set()
for r in index.by_id.values():
    all_paths.update(engine.record_source_paths(r))
base_hashes = {}
base_missing = set()
for rel in all_paths:
    p = REPO / rel
    if p.is_file():
        base_hashes[rel] = mc_store.compute_file_sha256(p)
    else:
        base_missing.add(rel)

matrix = []

# Condition A: Original repo, matching source revision, confirmed trigger
state_a = engine.WorktreeState(
    file_hashes=dict(base_hashes),
    missing_paths=frozenset(base_missing),
    confirmed_trigger_ids=frozenset([TARGET_ID]),
)
matrix.append(eval_condition(
    "A", "Original repo + matching source revision + confirmed trigger",
    state_a,
    provenance_valid="VALID (sha256 matches original repo)",
    current_freshness="FRESH (matching bytes)",
    target_applicability="APPLICABLE (independently confirmed trigger)",
    runtime_notes="Baseline pass: GRACE admits R-019 into applicable_advice.",
))

# Condition B: Original repo with changed source bytes (simulated stale sha256)
hashes_b = dict(base_hashes)
hashes_b[src_rel] = hashlib.sha256(b"modified-proposal-context-bytes").hexdigest()
state_b = engine.WorktreeState(
    file_hashes=hashes_b,
    missing_paths=frozenset(base_missing),
    confirmed_trigger_ids=frozenset([TARGET_ID]),
)
matrix.append(eval_condition(
    "B", "Original repo + changed source bytes (hash drift)",
    state_b,
    provenance_valid="VALID_HISTORICALLY (original commit 66e0df0 unchanged)",
    current_freshness="STALE (current file sha256 differs from recorded sha256)",
    target_applicability="APPLICABLE_IF_REVERIFIED (trigger confirmed, but source drifted)",
    runtime_notes="Fail-closed: runtime blocks R-019 as stale_source even though trigger was confirmed; couples current file hash drift with historical provenance.",
))

# Condition C: Separate read-only evidence location (not supported by current CLI/engine)
# Test what happens when target repo does not contain src_rel; WorktreeState has no separate evidence_root field!
has_evidence_root = any("evidence" in f for f in engine.WorktreeState.__dataclass_fields__)
state_c = engine.WorktreeState(
    file_hashes={k: v for k, v in base_hashes.items() if k != src_rel},
    missing_paths=frozenset(base_missing | {src_rel}),
    confirmed_trigger_ids=frozenset([TARGET_ID]),
)
matrix.append(eval_condition(
    "C", "Separate read-only evidence location (unsupported in current runtime)",
    state_c,
    provenance_valid="VALID_IN_SEPARATE_EVIDENCE_ROOT (verifiable externally)",
    current_freshness="N/A_FOR_TARGET_REPO (source lives in origin repo, not target)",
    target_applicability="APPLICABLE (independently verified against target)",
    runtime_notes=f"UNSUPPORTED LIMITATION: WorktreeState has no separate evidence_root parameter (has_evidence_root={has_evidence_root}). Runtime checks only target --repo, sees missing_source, and blocks R-019 fail-closed.",
))

# Condition D: Related repository with different source paths and independently verified applicability
state_d = engine.WorktreeState(
    file_hashes={},
    missing_paths=frozenset(all_paths),
    confirmed_trigger_ids=frozenset([TARGET_ID]),
)
matrix.append(eval_condition(
    "D", "Related repo with different source paths + verified applicability (e.g. callerlens)",
    state_d,
    provenance_valid="VALID_IN_ORIGIN_REPO (not present at same relative path in target repo)",
    current_freshness="UNCHECKABLE_IN_TARGET_REPO (different layout)",
    target_applicability="APPLICABLE (independently verified)",
    runtime_notes="Reproduces why triplet synthetic snapshots had to copy historical source files into callerlens: without origin repo paths in target worktree, GRACE blocks R-019 with missing_source.",
))

# Condition E: Superficially similar but incompatible repository (trigger NOT confirmed / absent)
state_e = engine.WorktreeState(
    file_hashes=dict(base_hashes),
    missing_paths=frozenset(base_missing),
    confirmed_trigger_ids=frozenset(),
    trigger_absent_ids=frozenset([TARGET_ID]),
)
matrix.append(eval_condition(
    "E", "Superficially similar but incompatible repo (trigger explicitly absent)",
    state_e,
    provenance_valid="VALID (source files present)",
    current_freshness="FRESH (matching bytes)",
    target_applicability="INAPPLICABLE (trigger absent)",
    runtime_notes="Correct fail-closed abstention: even with fresh provenance, absent trigger blocks admission.",
))

# Condition F: Missing or unverifiable historical evidence
state_f = engine.WorktreeState(
    file_hashes={k: v for k, v in base_hashes.items() if k != src_rel},
    missing_paths=frozenset(base_missing | {src_rel}),
    confirmed_trigger_ids=frozenset(),
)
matrix.append(eval_condition(
    "F", "Missing or unverifiable historical evidence (unconfirmed trigger + missing source)",
    state_f,
    provenance_valid="UNVERIFIABLE (historical source missing)",
    current_freshness="MISSING",
    target_applicability="UNVERIFIED",
    runtime_notes="Correct fail-closed abstention: blocked on missing_source.",
))

with (OUT / "PORTABILITY_MATRIX.jsonl").open("w") as f:
    for row in matrix:
        f.write(json.dumps(row) + "\n")

with (OUT / "events.jsonl").open("a") as f:
    f.write(json.dumps({
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "event": "WP3_T07_COMPLETE",
        "conditions": len(matrix),
        "has_separate_evidence_root": has_evidence_root,
    }) + "\n")
print(f"Wrote {len(matrix)} conditions to PORTABILITY_MATRIX.jsonl")
