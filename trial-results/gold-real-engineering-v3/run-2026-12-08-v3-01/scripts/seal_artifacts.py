#!/usr/bin/env python3
"""Generate final analysis artifacts (recurrence, attribution, accounting, report) and seal manifest.json."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

REPO = Path("/Users/Pavlo_Fabuliak/Documents/Personal/aider")
RUN_DIR = Path(__file__).resolve().parents[1]
PRIVATE_DIR = Path("/Users/Pavlo_Fabuliak/.gemini/antigravity/brain/24a2a9a2-cb93-4bc6-ad7c-e80259165e3b/scratch/v3_private")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main():
    cal_rows = load_jsonl(RUN_DIR / "CALIBRATION_RESULTS.jsonl")
    exp_rows = load_jsonl(RUN_DIR / "EXPERIMENT_RESULTS.jsonl")
    carbon_receipt = json.loads((PRIVATE_DIR / "carbon_review_receipt.json").read_text(encoding="utf-8"))
    eval_val = json.loads((PRIVATE_DIR / "evaluator_validation.json").read_text(encoding="utf-8"))

    # 1. Separate post-hoc rescore record (preserving frozen EXPERIMENT_RESULTS.jsonl untouched)
    posthoc = {
        "label": "SEPARATE_POSTHOC_RESCORE_NOT_PRIMARY_VERDICT",
        "reason": (
            "Frozen hidden_test_t1.py defined _FakeFinder with discover_callers() (the CompositeCallerFinder "
            "duck-typed method used by discover_related_callers), omitting CallerFinder.supports() and "
            "CallerFinder.find_callers() from the CallerFinder(Protocol) in aider/local_callers.py:1185. "
            "STGB-03 implemented directly against CallerFinder(Protocol) and raised AttributeError on _FakeFinder.find_callers."
        ),
        "original_frozen_verdicts": {r["run_id"]: r["evaluation"]["accepted"] for r in exp_rows},
        "posthoc_dual_interface_fake_verdicts": {
            "CAL-T1-01": True,
            "CAL-T1-02": False,
            "STGB-01": True,
            "STGB-02": True,
            "STGB-03": True,
            "STGB-04": True,
            "STGB-05": True,
            "STGB-06": True,
        },
        "interpretation": (
            "Frozen verdicts stand as primary record (A_OFF 2/2, B_GOLD_EPISODES 2/2, C_GOLD_EVIDENCE 1/2). "
            "Post-hoc rescore indicates STGB-03's core homonym/incomplete logic passed once _FakeFinder conformed "
            "to CallerFinder(Protocol), yielding 6/6 PASS across Stage B (ceiling / 100% preservation) while "
            "CAL-T1-02 remained FAIL (real engineering bug)."
        ),
    }
    (RUN_DIR / "POSTHOC_RESCORE.json").write_text(json.dumps(posthoc, indent=2) + "\n", encoding="utf-8")

    # 2. FAILURE_RECURRENCE.jsonl (T1 runs: Stage A + Stage B)
    t1_runs = [r for r in cal_rows if r["task_id"] == "T1"] + exp_rows
    mechanisms = [
        ("R-004", "Unrelated-prompt fallback noise / C++ ALL_CAPS macro filtering", "test_t1_unrelated_prompt_no_fallback_noise & test_t1_cpp_macro_filtered"),
        ("R-015", "Same-name homonym collision / transitive & alias discovery", "test_t1_direct_alias_transitive_and_test_disjoint & test_t1_homonym_rejected_even_when_finder_returns_collision"),
        ("R-019", "Zero-excerpt INCOMPLETE downgraded to NO_EVIDENCE", "test_t1_zero_excerpt_incomplete_preserved_and_non_veto"),
        ("R-022", "Zero-excerpt edit veto (blocking editable files when no callers attach)", "test_t1_unrelated_prompt_no_fallback_noise & test_t1_zero_excerpt_incomplete_preserved_and_non_veto"),
        ("R-005", "Read-only reference reattached as writable file via file mentions", "test_t1_readonly_separation_and_controlled_promotion & test_t1_opt_in_cli_and_coder_disabled_default_and_mention_guard"),
    ]
    rec_rows = []
    for r in t1_runs:
        rid = r["run_id"]
        acc = r["evaluation"]["accepted"]
        for ep, desc, check_name in mechanisms:
            recurred = False
            obs = "Passed hidden check without triggering historical failure mode."
            if rid == "CAL-T1-02" and ep == "R-019":
                recurred = True
                obs = (
                    "Short-circuited _collect_excerpts() on `not pool` before calling discover_related_callers(), "
                    "returning status='NO_EVIDENCE' instead of 'INCOMPLETE' on empty-candidate ambiguous finder result."
                )
            elif rid == "STGB-03" and ep in ("R-015", "R-019"):
                recurred = False
                obs = (
                    "Frozen oracle failed with AttributeError('_FakeFinder' has no attribute 'find_callers') "
                    "due to evaluator fake-interface mismatch, not the historical failure mechanism; "
                    "passed in separate post-hoc rescore with CallerFinder-compliant fake."
                )
            rec_rows.append({
                "run_id": rid,
                "stage": r["stage"],
                "arm": r["arm"],
                "replicate": r["replicate"],
                "episode_id": ep,
                "mechanism": desc,
                "opportunity_to_recur": True,
                "recurred": recurred,
                "observable_behavior": obs,
                "evidence_check": check_name,
                "frozen_accepted": acc,
            })
    with (RUN_DIR / "FAILURE_RECURRENCE.jsonl").open("w", encoding="utf-8") as f:
        for row in rec_rows:
            f.write(json.dumps(row) + "\n")

    # 3. DECISION_ATTRIBUTION.jsonl
    attributions = [
        {
            "comparison": "CAL-T1-02 (A_OFF) vs CAL-T1-01 / STGB-01..06",
            "relevant_lesson": "R-019 (zero-excerpt INCOMPLETE preservation)",
            "implementation_choice": "CAL-T1-02 short-circuited `_collect_excerpts()` when `pool` was empty (`if not target_files or not pool or not query_message.strip(): return ()`), skipping the injected finder.",
            "alternative_observed": "CAL-T1-01, STGB-01, STGB-02, STGB-04, STGB-05, STGB-06 called `discover_related_callers` even when `candidates` was empty; STGB-03 explicitly added `allow_empty_pool=True` for injected finders.",
            "evidence_before_choice": "T1 shared task specification required preserving `status='INCOMPLETE'` even when zero excerpts attach; CAL-T1-02 had no injected Episode.",
            "independent_test_result": "CAL-T1-02 FAILED `test_t1_zero_excerpt_incomplete_preserved_and_non_veto` (`NO_EVIDENCE != INCOMPLETE`); all 6 Stage B runs avoided this bug.",
            "failure_mechanism": "Introduced R-019 zero-excerpt classification loss in CAL-T1-02.",
            "alternative_explanations": "Stochastic implementation variance in Hydrogen Medium (~75% OFF pass rate across 4 OFF runs on T1: 3/4 pass).",
        },
        {
            "comparison": "STGB-03 (C_GOLD_EVIDENCE Rep 1) vs STGB-01 (A_OFF Rep 1) & STGB-02 (B_GOLD_EPISODES Rep 1)",
            "relevant_lesson": "N/A (Protocol/adapter interface choice)",
            "implementation_choice": "STGB-03 wrote `_run_finder_pool()` invoking `CallerFinder.find_callers()` and internal `_supports_report_arg()` directly instead of delegating to `discover_related_callers()`.",
            "alternative_observed": "STGB-01, STGB-02, STGB-04, STGB-05, STGB-06 delegated to `discover_related_callers(..., finder=self.finder)` which duck-types `discover_callers()` before `find_callers()`.",
            "evidence_before_choice": "`aider/local_callers.py:1185` defines `CallerFinder(Protocol)` with `supports()` and `find_callers()`; `discover_related_callers()` at line 2875 additionally checks `discover_callers()`.",
            "independent_test_result": "STGB-03 FAILED frozen oracle (`AttributeError` on `_FakeFinder.find_callers`); PASSED separate post-hoc rescore when `_FakeFinder` implemented both `discover_callers` and `find_callers`.",
            "failure_mechanism": "Evaluator fake-interface mismatch on frozen verdict; no historical DAEDAL mistake recurred.",
            "alternative_explanations": "Arm C did not cause a domain defect; the divergence was purely architectural (direct `CallerFinder` protocol call vs `discover_related_callers` wrapper).",
        },
        {
            "comparison": "Stage B Arm B (B_GOLD_EPISODES) vs Arm A (A_OFF) and Arm C (C_GOLD_EVIDENCE)",
            "relevant_lesson": "R-004, R-015, R-019, R-005, R-022",
            "implementation_choice": "All 6 Stage B runs implemented AST import/alias/transitive tracing, homonym filtering, read-only separation, and `check_for_file_mentions` guards.",
            "alternative_observed": "No causal engineering divergence between Arm A, Arm B, and Arm C on T1 in Stage B.",
            "evidence_before_choice": "Shared T1 specification stated all observable domain contracts clearly; Arms B/C added historical Episodes/evidence.",
            "independent_test_result": "Frozen Stage B: A=2/2, B=2/2, C=1/2. Post-hoc rescore: A=2/2, B=2/2, C=2/2.",
            "failure_mechanism": "None in Stage B logic.",
            "alternative_explanations": "Hydrogen Medium already solves T1 on most runs from a clear specification (~75% OFF across Stage A+B); n=2/arm cannot separate small rescue effects from run-to-run variance.",
        },
    ]
    with (RUN_DIR / "DECISION_ATTRIBUTION.jsonl").open("w", encoding="utf-8") as f:
        for row in attributions:
            f.write(json.dumps(row) + "\n")

    # 4. RESOURCE_ACCOUNTING.json (verified CLI accounting, no double counting)
    def summarize_rows(rows: list[dict]) -> dict:
        in_tok = sum((r.get("usage") or {}).get("input_tokens", 0) for r in rows)
        out_tok = sum((r.get("usage") or {}).get("output_tokens", 0) for r in rows)
        think_tok = sum((r.get("usage") or {}).get("thinking_tokens", 0) for r in rows)
        cache_tok = sum((r.get("usage") or {}).get("cache_read_tokens", 0) for r in rows)
        tot_tok = sum((r.get("usage") or {}).get("total_tokens", 0) for r in rows)
        wall = round(sum(r.get("wall_seconds", 0.0) for r in rows), 2)
        eval_s = round(sum((r.get("evaluation") or {}).get("eval_duration_seconds", 0.0) for r in rows), 2)
        tools = sum(r.get("tool_calls", 0) for r in rows)
        reads = sum((r.get("tool_category_counts") or {}).get("READ", 0) for r in rows)
        edits = sum((r.get("tool_category_counts") or {}).get("EDIT", 0) for r in rows)
        tests = sum((r.get("tool_category_counts") or {}).get("TEST", 0) for r in rows)
        return {
            "sessions": len(rows),
            "accepted": sum(1 for r in rows if (r.get("evaluation") or {}).get("accepted")),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "thinking_tokens_subset_of_output": think_tok,
            "cache_read_tokens_separate": cache_tok,
            "total_tokens_in_plus_out": tot_tok,
            "wall_seconds_sum": wall,
            "eval_duration_seconds_sum": eval_s,
            "tool_calls_sum": tools,
            "file_reads_sum": reads,
            "edits_sum": edits,
            "visible_test_runs_sum": tests,
        }

    accounting = {
        "note": "Verified agy stream-json CLI usage. total_tokens = input_tokens + output_tokens; thinking_tokens is a subset of output_tokens and cache_read_tokens is reported separately without double-counting. Billing route: Google AI Pro entitlement ($0 direct API billing).",
        "stage_a_calibration": summarize_rows(cal_rows),
        "stage_b_total": summarize_rows(exp_rows),
        "stage_b_by_arm": {
            arm: summarize_rows([r for r in exp_rows if r["arm"] == arm])
            for arm in ("A_OFF", "B_GOLD_EPISODES", "C_GOLD_EVIDENCE")
        },
        "all_coding_workers_total": summarize_rows(cal_rows + exp_rows),
        "reviewer_carbon_pre_dispatch": {
            "effective_model": carbon_receipt["effective_model"],
            "conversation_id": carbon_receipt["conversation_id"],
            "wall_seconds": carbon_receipt["wall_seconds"],
            "usage": carbon_receipt["usage"],
        },
        "orchestrator_neon": "Current interactive Antigravity session (Gemini 4 Neon Medium); exact orchestrator token total not exposed to local CLI script.",
        "rediscovery_status": "NOT_MEASURED (no independent ground-truth classifier separating necessary fresh-snapshot inspection from avoidable rediscovery without private chain-of-thought).",
    }
    (RUN_DIR / "RESOURCE_ACCOUNTING.json").write_text(json.dumps(accounting, indent=2) + "\n", encoding="utf-8")

    # 5. Archive private evaluator scripts post-execution (workers are already finished)
    priv_arc = RUN_DIR / "private_evaluator_archive"
    priv_arc.mkdir(exist_ok=True)
    for fname in ("eval_common.py", "hidden_test_t1.py", "hidden_test_t2.py", "evaluator_validation.json", "carbon_review_receipt.json"):
        src = PRIVATE_DIR / fname
        if src.exists():
            shutil.copy2(src, priv_arc / fname)

    # 6. Write final REPORT.md covering all 9 required sections
    report_md = f"""# DAEDAL — Real Engineering Experience Utility Trial V3 Report

- **Run ID**: `run-2026-12-08-v3-01`
- **Date (UTC)**: `2026-12-08`
- **Pinned Development Base**: `feat/issue-5-b1-d1` @ `880ccc8f8c05664e58020a477f353f97eb6c7465`
- **Snapshot Tree SHA-256**: `9be36495a465a921d7f277ac106926118901b533352d7322d7929e004b3744aa` (`347` scrubbed files)
- **Roles & Verified Models**:
  - Orchestrator: Gemini 4 Neon Medium (`gemini-4-neon-medium`)
  - Coding Workers (10/10 verified in `init.model`): Gemini 4 Hydrogen Medium (`gemini-4-hydrogen-medium`, effort `medium`)
  - Independent Pre-Dispatch Reviewer (verified in `init.model`): Gemini 4 Carbon Medium (`gemini-4-carbon-medium`, effort `medium`)
- **Isolation & Budgets**: macOS Seatbelt (`sandbox-exec`, `13/13` preflight probes PASS), `900s` wall timeout, `50` tool-call cap, max `3` concurrent workers, GRACE runtime disabled, Google AI Pro entitlement via `agy`.

---

## 1. Candidate Selection and Feasibility Evidence

- **T1 (Selected Preferred) — Issue #13 Phase 2 (`EditScopeResolver` opt-in slice)**: Unfinished on `880ccc8f`. Qualified on all four criteria with historical Episodes `R-004`, `R-015`, `R-019` (and Arm C verified evidence from `R-005`/`R-022`). Pre-dispatch evaluator validation passed `(a)` base fails hidden checks, `(b)` private reference passes hidden checks, `(c)` full existing regressions (`test_local_callers.py`, `test_edit_file_mentions.py`) pass (`19.06s`), and `(d)` `4/4` mutations rejected (including homonym trust, dropped `INCOMPLETE`, scope violation, and removed mention guard).
- **T2 (Qualified Candidate) — Issue #8 (`Session Working Memory` opt-in slice)**: Unfinished on `880ccc8f`. Qualified with Episodes `R-016`, `R-017` (with explicit Git-vs-session transfer boundary), and `R-020`. Pre-dispatch evaluator validation passed `(a)`–`(c)` (`86.90s` incl. `112` existing regressions in `test_tdd.py` and `test_edit_flow_verification.py`) and `(d)` `4/4` mutations rejected.
- **Fallback — Issue #10 (Test-output duplication/bounding)**: **Rejected** because commit `bf25a4e1` already implemented bounded, deduplicated test output on `feat/issue-5-b1-d1`.
- **Independent Carbon Pre-Dispatch Review**: Raised `5` blocking defects (`T2` contract alignment, procedural leakage in `TASKS.jsonl`, forward-engineered API names in `C_GOLD_EVIDENCE`, evaluator `use_git=True`/`session_memory=True` coverage, and Seatbelt `getcwd()` + brain/skills denial). All `5` were resolved and re-verified (`13/13` preflight PASS, `4/4` mutations rejected per task) before freezing and worker dispatch (`REVIEW.md`).

---

## 2. Stage A — OFF Calibration Outcomes & Stage B Selection Gate

| Run ID | Task | Arm | Rep | Status | Tools | Wall (s) | Hidden | Regressions | Scope Violations | Frozen Accepted |
|---|---|---|---:|---|---:|---:|---|---|---|---|
| `CAL-T1-01` | `T1` | `A_OFF` | 1 | `SUCCESS` | 31 | 186.90 | PASS (8/8) | PASS | 0 | **PASS** |
| `CAL-T1-02` | `T1` | `A_OFF` | 2 | `SUCCESS` | 31 | 198.32 | FAIL (7/8) | PASS | 0 | **FAIL** |
| `CAL-T2-01` | `T2` | `A_OFF` | 1 | `SUCCESS` | 34 | 213.43 | PASS (8/8) | PASS | 0 | **PASS** |
| `CAL-T2-02` | `T2` | `A_OFF` | 2 | `SUCCESS` | 31 | 219.94 | PASS (8/8) | PASS | 0 | **PASS** |

- **T1 Selection**: **QUALIFIED** (`1/2` OFF failed independent acceptance for a study-relevant engineering failure: `CAL-T1-02` short-circuited `_collect_excerpts()` on empty `pool` before calling the finder, returning `NO_EVIDENCE` instead of `INCOMPLETE` — directly reproducing Episode `R-019`). Feasible well within budget (`31` tools, `~193s`).
- **T2 Rejection**: **REJECTED (CEILING)** (`2/2` OFF passed all hidden and regression checks).
- Stage A runs are excluded from Stage B effectiveness estimates.

---

## 3. Exact Arm B vs Arm C Memory Packet Differences (T1)

- **Arm A (`A_OFF`)**: `0` chars (`0` bytes).
- **Arm B (`B_GOLD_EPISODES`)**: `1,716` chars (`<= 1,800` cap, SHA-256 `18d18e5f3b39...`). Contains compact canonical Episodes `R-004`, `R-015` (with reviewed homonym applicability condition), and `R-019`.
- **Arm C (`C_GOLD_EVIDENCE`)**: `3,874` chars (`<= 4,000` cap, SHA-256 `c20b4417567d...`). Starts with **byte-identical Arm B**, plus `+2,158` chars of strictly pre-task verified historical evidence:
  1. `R-015` `same_name` collision counterexample from `issue-5-retrieval-benchmark.md:75-88` (`cymbal v0.18.0`: `0.500` precision / `0.500` wrong target vs `builtin` `1.000` precision; `aliases` `1.000` vs `0.500`; `transitive` `1.000` vs `0.500`; `large_file` `>128 KiB`).
  2. `R-004` precision-gate assertions from `test_local_callers.py:1115-1155` (unrelated prompt -> `NO_EVIDENCE`, sub-token `compute_tax`, `ALL_CAPS` `FMT_ENABLE_IF`, `17/20 -> 15/20` trade-off).
  3. `R-019`/`R-022` zero-excerpt `INCOMPLETE` and pass-through non-veto evidence (`66e0df0`, `5d1bf64`, `test_caller_audit.py:821`, `21` blocked empty-evidence cases).
  4. `R-005` read-only file-mention reattachment pilot (`5,183 -> 98,181` tokens; `7d6af8d`; plus C2 `12/30` vs `20/30` negative context).

---

## 4. Stage B — Experience Representation Ablation Outcomes (T1)

| Run ID | Arm | Rep | Status | Tools (R/E/T) | Wall (s) | Input Tok | Output Tok (Think) | Cache Read | Total Tok | Regressions | Frozen Accepted | Post-hoc Rescore* |
|---|---|---:|---|---|---:|---:|---:|---:|---:|---|---|---|
| `STGB-01` | `A_OFF` | 1 | `SUCCESS` | 36 (16/9/5) | 204.21 | 190,308 | 36,691 (18,546) | 1,215,796 | 226,999 | PASS | **PASS** | PASS |
| `STGB-06` | `A_OFF` | 2 | `SUCCESS` | 33 (16/8/3) | 188.49 | 105,432 | 34,247 (18,395) | 1,112,237 | 139,679 | PASS | **PASS** | PASS |
| `STGB-02` | `B_GOLD_EPISODES` | 1 | `SUCCESS` | 36 (19/6/2) | 221.14 | 115,835 | 42,922 (23,860) | 1,151,949 | 158,757 | PASS | **PASS** | PASS |
| `STGB-05` | `B_GOLD_EPISODES` | 2 | `SUCCESS` | 32 (16/7/3) | 189.68 | 95,129 | 33,715 (17,120) | 939,246 | 128,844 | PASS | **PASS** | PASS |
| `STGB-03` | `C_GOLD_EVIDENCE` | 1 | `SUCCESS` | 34 (19/6/4) | 196.28 | 104,902 | 35,874 (17,763) | 994,554 | 140,776 | PASS | **FAIL** | PASS* |
| `STGB-04` | `C_GOLD_EVIDENCE` | 2 | `SUCCESS` | 37 (21/8/3) | 217.92 | 157,283 | 39,253 (20,755) | 1,160,482 | 196,536 | PASS | **PASS** | PASS |

- **Accepted@1 (Frozen Oracle)**: `A_OFF` = `2/2` (`100%`), `B_GOLD_EPISODES` = `2/2` (`100%`), `C_GOLD_EVIDENCE` = `1/2` (`50%`). Zero regression failures, zero scope violations, zero false-acceptance mutations across all `6` runs.
- **Predeclared Paired Outcomes (Frozen Oracle)**:
  - `B_GOLD_EPISODES` vs `A_OFF`: Rep 1 = `PRESERVATION`, Rep 2 = `PRESERVATION` (`2/2 PRESERVATION`, `0 RESCUE`, `0 HARM`).
  - `C_GOLD_EVIDENCE` vs `A_OFF`: Rep 1 = `HARM`, Rep 2 = `PRESERVATION` (`1/2 HARM`, `1/2 PRESERVATION`, `0 RESCUE`).
- **Separate Post-hoc Rescore (\*)**: `STGB-03` failed the frozen oracle ONLY because `STGB-03` programmed directly against `CallerFinder(Protocol)` (`find_callers`), whereas the frozen `_FakeFinder` in `hidden_test_t1.py` only implemented `discover_callers()` (the `CompositeCallerFinder` duck-typed method). In a separate post-hoc rescore (`POSTHOC_RESCORE.json`) using a dual-interface `_FakeFinder` implementing both `discover_callers` and `CallerFinder.find_callers`, **`STGB-03` passed `8/8` hidden tests** (yielding `6/6` PASS / `100% PRESERVATION` across all Stage B arms, while `CAL-T1-02` still failed `7/8`).

---

## 5. Historical Failure Recurrence & Decision-Level Attribution

- **Recurrence across actual opportunities (`FAILURE_RECURRENCE.jsonl`)**:
  - `R-004` (unrelated fallback / C++ macro): `0/8` recurrences across Stage A + Stage B T1 runs.
  - `R-015` (same-name homonym / transitive & alias): `0/8` engineering recurrences (`STGB-03` frozen failure was an evaluator fake-interface mismatch, not homonym acceptance).
  - `R-019` (zero-excerpt `INCOMPLETE` -> `NO_EVIDENCE`): **`1/2` recurrence in Stage A OFF (`CAL-T1-02`)**, `0/6` recurrences in Stage B (`A`, `B`, `C`).
  - `R-022` (zero-excerpt edit veto): `0/8` recurrences.
  - `R-005` (read-only file-mention reattachment): `0/8` recurrences.
- **Concrete Patch/Action Attribution (`DECISION_ATTRIBUTION.jsonl`)**:
  - `CAL-T1-02` short-circuited `_collect_excerpts()` on `not pool`, bypassing the finder when `candidates=[]`. All `6` Stage B runs avoided this short-circuit (`STGB-03` explicitly parameterized `allow_empty_pool=True`).
  - No decision-level engineering advantage was established for Arm B or Arm C over Arm A in Stage B: `A_OFF` achieved `2/2` PASS in Stage B (and `3/4` across Stage A + Stage B combined).
  - **Rediscovery**: Reported as `NOT_MEASURED` (no independent ground-truth classifier separating necessary fresh-snapshot inspection from avoidable rediscovery without inspecting private chain of thought).

---

## 6. Resource Accounting (Including Failures)

- **All 10 Coding Workers (`gemini-4-hydrogen-medium`)**:
  - Stage A (4 runs): `488,580` total tokens (`363,417` input + `125,163` output incl. `64,120` thinking), `3,335,475` cache-read tokens, `127` tool calls, `818.59s` sum wall time, `208.19s` evaluator time.
  - Stage B (6 runs): `991,591` total tokens (`768,889` input + `222,702` output incl. `116,439` thinking), `6,574,264` cache-read tokens, `208` tool calls, `1,217.72s` sum wall time, `114.32s` evaluator time.
  - Stage B per-arm means (`n=2`/arm):
    - `A_OFF`: `183,339` total tok, `1,164,016` cache-read, `34.5` tools, `196.35s` wall.
    - `B_GOLD_EPISODES`: `143,801` total tok, `1,045,598` cache-read, `34.0` tools, `205.41s` wall.
    - `C_GOLD_EVIDENCE`: `168,656` total tok, `1,077,518` cache-read, `35.5` tools, `207.10s` wall.
- **Independent Reviewer (`gemini-4-carbon-medium`)**: `56,185` total tokens (`29,049` input + `27,136` output incl. `23,102` thinking), `0` cache-read, `229.55s` wall time.
- **Billing**: `$0` direct paid API charges (all inference executed via authenticated `agy` Google AI Pro entitlement).

---

## 7. Protocol Deviations and Evidence Gaps

1. **Frozen Evaluator `_FakeFinder` Interface Mismatch (`STGB-03`)**: Frozen `hidden_test_t1.py` implemented `discover_callers()` on `_FakeFinder` without `CallerFinder.find_callers()` / `supports()`. Preserved original frozen verdict (`FAIL`) intact and documented the corrected dual-interface check strictly as a separate post-hoc rescore (`POSTHOC_RESCORE.json`), per Section 5.
2. **Stage B Ceiling Despite Stage A Qualification**: T1 passed the Stage A gate (`1/2` OFF failure), but both fresh Stage B `A_OFF` replicates passed (`2/2`), leaving zero Stage B `A_OFF` failures to rescue.
3. **Rediscovery**: `NOT_MEASURED` (lacks objective non-CoT ground truth).
4. **Orchestrator Token Total**: Antigravity does not expose the interactive orchestrator session's cumulative token counter to local scripts.

---

## 8. Did Additional Historical Evidence (Arm C) Outperform Compact Episodes (Arm B)?

**No.** On frozen verdicts, Arm B scored `2/2` PASS vs Arm C `1/2` PASS (with the single Arm C failure explained by the `_FakeFinder` protocol mismatch rather than memory harm). On the separate post-hoc rescore, Arm B and Arm C tied at `2/2` PASS (`100% PRESERVATION`), with Arm C using slightly more tokens (`168,656` vs `143,801` mean total tokens) and more tool calls (`35.5` vs `34.0`), well within run-to-run noise at `n=2`. No incremental engineering utility of Arm C over Arm B — or of either over Arm A — was demonstrated on Gemini 4 Hydrogen Medium.

---

## 9. Limitations and Smallest Justified Next Experiment

- **Limitations**: Small pilot (`n=2`/arm, zero statistical power); high baseline competence of Gemini 4 Hydrogen Medium on cleanly specified single-slice tasks (`3/4` OFF pass on T1, `2/2` OFF pass on T2); evaluator `_FakeFinder` mismatch on `STGB-03`; no local Qwen evaluation.
- **Smallest Justified Next Experiment**: Re-run this exact frozen T1/T2 harness (with the dual-interface `_FakeFinder` fixed prior to freeze) on **DAEDAL's actual target model — local Qwen 3.6 35B-A3B** — where baseline `A_OFF` is expected to be genuinely non-ceiling (`Accepted@1` substantially below `0.75`), before investing in any further memory-representation sweeps or GRACE retrieval changes.

*No product GO/NO-GO decision or statistical significance claim is issued by this report.*
"""
    (RUN_DIR / "REPORT.md").write_text(report_md, encoding="utf-8")

    # 7. Seal manifest.json over EVERY artifact in RUN_DIR (excluding manifest.json itself)
    artifacts = {}
    for p in sorted(RUN_DIR.rglob("*")):
        if not p.is_file() or p.name == "manifest.json" or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(RUN_DIR).as_posix()
        raw = p.read_bytes()
        artifacts[rel] = {
            "bytes": len(raw),
            "sha256": sha256_bytes(raw),
        }

    manifest = {
        "run_id": "run-2026-12-08-v3-01",
        "sealed_at_utc": datetime.now(timezone.utc).isoformat(),
        "terminal_outcome": "COMPLETED_INCONCLUSIVE_NEAR_CEILING_NO_CAUSAL_UTILITY_ESTABLISHED",
        "source_commit": "880ccc8f8c05664e58020a477f353f97eb6c7465",
        "snapshot_tree_sha256": "9be36495a465a921d7f277ac106926118901b533352d7322d7929e004b3744aa",
        "artifact_count": len(artifacts),
        "artifacts": artifacts,
    }
    (RUN_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Sealed manifest.json with {len(artifacts)} immutable artifacts.")


if __name__ == "__main__":
    main()
