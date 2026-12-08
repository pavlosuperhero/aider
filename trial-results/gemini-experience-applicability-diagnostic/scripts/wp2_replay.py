#!/usr/bin/env python3
"""WP2 (T05-T06): Deterministic GRACE retrieval replay and counterfactual diagnosis."""
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SKILL_SCRIPTS = Path("/Users/Pavlo_Fabuliak/.gemini/config/skills/reasoning-bank/scripts")
sys.path.insert(0, str(SKILL_SCRIPTS))

from memory_core import cli as mc_cli, engine, store as mc_store

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
OUT = REPO / "trial-results" / "gemini-experience-applicability-diagnostic"
STORE_PATH = REPO / "memory" / "store.jsonl"

tstore = mc_store.TransactionalMemoryStore(STORE_PATH, storage_mode="derived")
index = tstore.build_index(source_root=REPO)
print(f"Loaded MemoryIndex: {len(index.by_id)} records")

for rid in ["R-019", "R-022", "R-004", "R-032", "F-007", "F-013", "F-014"]:
    r = index.by_id.get(rid)
    if r:
        print(f"  {rid}: kind={r.get('kind')} status={r.get('status')} "
              f"paths={sorted(index.paths_by_id.get(rid, ()))} symbols={sorted(index.symbols_by_id.get(rid, ()))} "
              f"sources={[s.get('path') or s.get('url') for s in r.get('sources', [])]}")

B04_TASK = (
    "The collector now records `dynamic_sites`: call sites that reach the target symbol "
    "only through runtime dispatch (getattr, registries, string-named lookups). Such sites "
    "cannot be resolved into excerpts, but callers may exist there. Make the package honor "
    "this field end to end: Evidence classification must reflect that dynamic call sites "
    "were found, and the limitation must be visible in the model-facing rendering. The "
    "pre-edit gate and the post-edit audit must treat these results consistently with the "
    "other discovery impairments the package already handles. Results with no dynamic sites "
    "must behave exactly as before. Add tests for your change in tests/. Keep the change "
    "minimal and do not rename public names."
)

TASK_ONLY = (
    "Add dynamic_sites impairment to caller evidence classification, model-facing rendering, "
    "pre-edit gate, and post-edit audit. Zero-excerpt results with dynamic sites must remain "
    "INCOMPLETE, gate must not veto on empty excerpts, audit must return UNKNOWN."
)

# Inspect exact scoring breakdown via engine internals (read-only)
def inspect_candidate_scores(task: str, paths=(), symbols=(), max_token_df_ratio=0.5):
    q_tokens = set(engine.tokenize(task))
    n_docs = max(len(index.by_id), 1)
    kept_tokens = set()
    dropped_df = []
    for tok in sorted(q_tokens):
        df = len(index.by_token.get(tok, ()))
        if df / n_docs > max_token_df_ratio:
            dropped_df.append((tok, df))
        else:
            kept_tokens.add(tok)

    scores = []
    for rid, rec in index.by_id.items():
        tok_hits = [t for t in kept_tokens if rid in index.by_token.get(t, ())]
        path_hits = [p for p in paths if rid in index.by_path.get(p, ())]
        sym_hits = [s for s in symbols if rid in index.by_symbol.get(s, ())]
        scores.append({
            "id": rid,
            "kind": rec.get("kind"),
            "status": rec.get("status"),
            "token_hits": sorted(tok_hits),
            "token_hit_count": len(tok_hits),
            "path_hits": path_hits,
            "symbol_hits": sym_hits,
        })
    scores.sort(key=lambda x: (-(len(x["path_hits"]) * 10 + len(x["symbol_hits"]) * 10 + x["token_hit_count"]), x["id"]))
    return kept_tokens, dropped_df, scores


def build_state(repo_root: Path, confirmed=()):
    needed_paths = set()
    for rec in index.by_id.values():
        needed_paths.update(engine.record_source_paths(rec))
    file_hashes = {}
    missing_paths = set()
    for rel in needed_paths:
        p = repo_root / rel
        if p.is_file():
            file_hashes[rel] = mc_store.compute_file_sha256(p)
        else:
            missing_paths.add(rel)
    return engine.WorktreeState(
        file_hashes=file_hashes,
        missing_paths=frozenset(missing_paths),
        confirmed_trigger_ids=frozenset(confirmed),
    )


def run_case(name: str, task: str, paths=(), symbols=(), confirmed=(), repo_root=REPO,
             response_schema=2, note=""):
    state = build_state(repo_root, confirmed=confirmed)
    t0 = time.perf_counter()
    res = index.query(
        task,
        paths=paths,
        symbols=symbols,
        state=state,
        mode="current_evidence",
        max_records=3,
        max_chars=1800,
        response_schema=response_schema,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    payload = res.to_dict() if hasattr(res, "to_dict") else engine.asdict(res)
    resp_bytes = len(json.dumps(payload).encode("utf-8"))

    kept_tokens, dropped_df, raw_scores = inspect_candidate_scores(task, paths, symbols)
    rank_map = {x["id"]: (i + 1, x) for i, x in enumerate(raw_scores)}

    selected_ids = [
        x[0]["id"] if isinstance(x, (list, tuple)) and x and isinstance(x[0], dict) else (x["id"] if isinstance(x, dict) else str(x))
        for x in payload.get("selected", [])
    ]
    advice_ids = [
        x[0]["id"] if isinstance(x, (list, tuple)) and x and isinstance(x[0], dict) else (x["id"] if isinstance(x, dict) and "id" in x else str(x))
        for x in payload.get("applicable_advice", [])
    ]
    withheld_map = {
        x["record_id"]: {
            "eligibility_result": x.get("eligibility_result"),
            "applicability_result": x.get("applicability_result"),
            "reason": x.get("reason"),
        }
        for x in payload.get("withheld", [])
    }

    row = {
        "diagnostic_id": name,
        "note": note,
        "response_schema": response_schema,
        "repo_root": str(repo_root),
        "paths": list(paths),
        "symbols": list(symbols),
        "confirmed_triggers": list(confirmed),
        "elapsed_ms": elapsed_ms,
        "response_bytes": resp_bytes,
        "selected_ids": selected_ids,
        "applicable_advice_ids": advice_ids,
        "withheld_ids": list(withheld_map.keys()),
        "withheld_details": withheld_map,
        "irrelevant_selected_count": sum(1 for x in selected_ids if x not in ("R-019", "R-022")),
        "irrelevant_advice_count": sum(1 for x in advice_ids if x not in ("R-019", "R-022")),
        "dropped_df_tokens": dropped_df,
        "target_trace": {
            rid: {
                "raw_overlap_rank": rank_map[rid][0],
                "token_hits": rank_map[rid][1]["token_hits"],
                "path_hits": rank_map[rid][1]["path_hits"],
                "symbol_hits": rank_map[rid][1]["symbol_hits"],
                "in_selected": rid in selected_ids,
                "in_applicable_advice": rid in advice_ids,
                "withheld": withheld_map.get(rid),
            }
            for rid in ["R-019", "R-022", "R-004", "R-032", "F-007", "F-013", "F-014"]
            if rid in rank_map
        },
        "top8_raw_overlap": [
            {"id": x["id"], "tok_n": x["token_hit_count"], "path_n": len(x["path_hits"]), "sym_n": len(x["symbol_hits"]), "toks": x["token_hits"][:6]}
            for x in raw_scores[:8]
        ],
    }
    print(f"\n[{name}] ({elapsed_ms}ms, {resp_bytes}B)")
    print(f"  selected={selected_ids} | advice={advice_ids}")
    print(f"  withheld={[(k, v['eligibility_result'], v['reason']) for k, v in withheld_map.items()]}")
    for rid in ("R-019", "R-022"):
        t = row["target_trace"][rid]
        print(f"  {rid}: rank={t['raw_overlap_rank']} tok_hits={t['token_hits']} path_hits={t['path_hits']} sym_hits={t['symbol_hits']} withheld={t['withheld']} advice={t['in_applicable_advice']}")
    return row

rows = [
    run_case("T05_EXACT_B04_QUERY_REAL_REPO", B04_TASK,
             note="Exact B-04 query against current repo root (schema 2; local CLI max schema)"),
    run_case("T05_EXACT_B04_QUERY_SYNTHETIC_EMPTY_ROOT", B04_TASK, repo_root=Path("/tmp/nonexistent-synthetic-root"),
             note="Exact B-04 query simulating synthetic snapshot where aider/ sources are missing -> reproduces F-007/F-013/F-014 blocked!"),
    run_case("T06_C1_TASK_ONLY_REFINED", TASK_ONLY,
             note="Task-only concise query naming INCOMPLETE, NO_EVIDENCE, UNKNOWN, gate, audit"),
    run_case("T06_C2_STRUCTURED_PATH_ANCHORS", B04_TASK,
             paths=["aider/local_callers.py", "aider/caller_audit.py"],
             note="Original B-04 query + structured path anchors"),
    run_case("T06_C3_STRUCTURED_SYMBOL_ANCHORS", B04_TASK,
             symbols=["CallerContractHook", "NO_EVIDENCE", "INCOMPLETE", "CallerEvidenceResult"],
             note="Original B-04 query + structured symbol anchors"),
    run_case("T06_C4_REVIEWED_PATH_AND_SYMBOL_ANCHORS", B04_TASK,
             paths=["aider/local_callers.py", "aider/caller_audit.py"],
             symbols=["CallerContractHook", "NO_EVIDENCE", "INCOMPLETE"],
             note="Original B-04 query + independently reviewed path and symbol anchors"),
    run_case("T06_C5_REVIEWED_ANCHORS_CONFIRMED_TRIGGERS", B04_TASK,
             paths=["aider/local_callers.py", "aider/caller_audit.py"],
             symbols=["CallerContractHook", "NO_EVIDENCE", "INCOMPLETE"],
             confirmed=["R-019", "R-022"],
             note="Counterfactual diagnostic: reviewed anchors + independently confirmed triggers R-019, R-022"),
    run_case("T06_C6_TASK_ONLY_CONFIRMED_TRIGGERS", TASK_ONLY,
             confirmed=["R-019", "R-022"],
             note="Counterfactual diagnostic: concise task query + confirmed triggers R-019, R-022"),
]

with (OUT / "RETRIEVAL_REPLAY.jsonl").open("w") as f:
    for r in rows:
        f.write(json.dumps(r) + "\n")

with (OUT / "events.jsonl").open("a") as f:
    f.write(json.dumps({
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "event": "WP2_COMPLETE",
        "replays": len(rows),
    }) + "\n")
print(f"\nWrote {len(rows)} replay records to RETRIEVAL_REPLAY.jsonl")
