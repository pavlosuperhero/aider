# DAEDAL — Real Engineering Experience Utility Trial V3 Report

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
