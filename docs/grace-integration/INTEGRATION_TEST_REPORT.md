# WP7, WP0 & PR #21 Corrective Pass — Reconciled Integration & Regression Test Report (`INTEGRATION_TEST_REPORT.md`)

- **Branch**: `feat/grace-context-provider`
- **STARTING_MAIN_SHA**: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
- **BASELINE_SHA**: `12b2218e8f1c4f0ecb5448a503416135a64dbc61`
- **CODE_COMPLETE_SHA**: `d154e08810cef8ec163b38e163a5b89fd4067aeb`
- **PRIOR_REVIEWED_SHA**: `f37f60f71e0d7588dbe9790c2cf972601a5146f2`
- **CORRECTIVE_P0_SHA**: `ff3d5389df320f7eccd9afbe66f7460f8d82d0c2`
- **FULL_SUITE_VERIFIED_HEAD_SHA**: `4524fff0143ad9772d8ccebdb50463122f9bda74`
- **GRACE_V020_SHA**: `1e3dd9a63a8f5e45c056219710f1855f447afbd9`
- **Test Runner**: `/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest` (Python 3.12.13, pytest 9.2.0)
- **Dispatched Experimental Worker Sessions**: `0`
- **Follow-Up Live Execution Issue**: https://github.com/pavlosuperhero/aider/issues/22

## 1. Fresh Full-Suite Execution on `4524fff0143ad9772d8ccebdb50463122f9bda74`

All three offline suites and profile validation were freshly executed directly on reviewed HEAD `4524fff0143ad9772d8ccebdb50463122f9bda74` (zero stale counts carried forward):

| Suite | Exact Command | Passed | Failed | Skipped | Duration | Receipt / Log Path |
|---|---|---:|---:|---:|---:|---|
| Corrective (`P0.1`–`P0.4`, WP10, WP12, receipts, Track F) + WP7 + `god_trials` | `PYTHONPATH=. /Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest -q tests/basic/test_grace_pr21_corrective.py tests/basic/test_grace.py tests/basic/test_grace_composition.py tests/basic/test_god_trials.py` | 64 | 0 | 0 | 13.27s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/tasks/task-340.log` |
| Offline Profile & Registry Validation (9 profiles, 0 LLM calls) | `python3 -m scripts.god_trials validate` | PASS (9/9) | 0 | 0 | <1s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/tasks/task-340.log` |
| Real Pinned GRACE `v0.2.0` CLI Contract | `PYTHONPATH=. /Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest -v tests/basic/test_grace_cli_contract.py` | 6 | 0 | 0 | 1.38s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/steps/341/output.txt` |
| Existing DAEDAL Regression Suites (9 suites) | `PYTHONPATH=. /Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest -q tests/basic/test_oracle.py tests/basic/test_oracle_integration.py tests/basic/test_tdd.py tests/basic/test_test_output_context.py tests/basic/test_local_callers.py tests/basic/test_caller_audit.py tests/basic/test_edit_file_mentions.py tests/basic/test_edit_flow_verification.py tests/basic/test_project_facts.py` | 384 | 0 | 0 | 96.04s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/tasks/task-342.log` |
| **Observed Total (`4524fff0`)** | | **454** | **0** | **0** | | **0 live LLM calls** |

### Per-File Breakdown of the 64 GRACE / Harness Tests
- `tests/basic/test_grace_pr21_corrective.py`: **8** (`4` P0.1–P0.4 captured-request tests + `4` WP10/WP12/candidate-receipt/Track-F tests)
- `tests/basic/test_grace.py`: **35** (`34` WP7 parametrized unit tests + `1` WP15 hardening test)
- `tests/basic/test_grace_composition.py`: **10** (WP7 DAEDAL/Oracle/GRACE composition tests)
- `tests/basic/test_god_trials.py`: **11** (offline safety, isolation, metrics, ledger, registry tests)

## 2. Complete Test Count Progression (`445` → `446` → `450` → `454`)

| Count | Commit | Delta & Exact Explanation |
|---:|---|---|
| **445** | `d154e088` (initial Phase 2) | `34` (`test_grace.py`) + `10` (`test_grace_composition.py`) + `6` (`test_grace_cli_contract.py`) + `11` (`test_god_trials.py`) + `384` (9 DAEDAL regressions). |
| **446** | `d87e5daf` (WP15 hardening) | `+1` (`test_wp15_hardening_attribute_quote_escaping_and_lifecycle_fail_closed` in `tests/basic/test_grace.py`). |
| **450** | `ff3d5389` (P0.1–P0.4 corrective) | `+4` (`test_p0_1`, `test_p0_2`, `test_p0_3`, `test_p0_4` in `tests/basic/test_grace_pr21_corrective.py`). |
| **454** | `4524fff0` (WP10/WP12/receipts/Track F) | `+4` (`test_wp10_evaluator_qualification_...`, `test_wp12_rendered_inputs_...`, `test_verification_candidate_digest_...`, `test_track_f_oracle_version_sensitive_doc_task_plan` in `tests/basic/test_grace_pr21_corrective.py`), all freshly rerun and observed on `4524fff0`. |

## 3. Before / After Corrective Findings Table (`f37f60f7` → `ff3d5389` → `4524fff0`)

| Finding | Reviewed Behavior on `f37f60f7` (Before) | Fix / Disposition | Observed Result on `4524fff0` | Evidence Path |
|---|---|---|---|---|
| `P0.1` Freshness at delivery | **FAIL** on `f37f60f7`: mutating already-dirty `src/service.py` bytes left porcelain unchanged and delivered stale `F-DIRTY-1`. | `compute_worktree_fingerprint()` hashes bytes of dirty tracked files & cited `sources[].path` (`rstrip("\r\n")`); `GraceSession.context_messages()` runs `revalidate_before_delivery()`. | **PASS** | `aider/grace.py`, `tests/basic/test_grace_pr21_corrective.py` |
| `P0.2` EVENT delivery once | **FAIL** on `f37f60f7`: `2` `<grace_memory>` envelopes in continuation + carry-over on new turn. | Single-owner rendering in `GraceSession.context_messages()`; continuations no longer duplicate packet bytes; `clear_turn_context()` on fresh user turns in `event` mode. | **PASS** | `aider/grace.py`, `aider/coders/base_coder.py`, `tests/basic/test_grace_pr21_corrective.py` |
| `P0.3` Combined budget enforcement | **FAIL** on `f37f60f7`: hardcoded `0`s, non-GRACE blocks not physically shed, receipts stale, no mandatory abort. | Runtime `token_count` (with conservative `char_estimate` fallback), physical shedding of GRACE/Oracle/repo_map/non-test `done` history, post-shed `GraceDeliveryReceipt` update, and pre-dispatch abort on `budget_exceeded_by_mandatory`. | **PASS** | `aider/coders/base_coder.py`, `aider/grace.py`, `tests/basic/test_grace_pr21_corrective.py` |
| `P0.4` & Track A Smoke Plan | **FAIL** on `f37f60f7`: missing dedicated 4-slot smoke profile; proposal pointed at 16-slot profile. | Added `scripts/god_trials/profiles/track_a_smoke.json` (1 task, 4 arms, 4 slots, 300s/slot, `early` GRACE, distinct runner vs snapshot rev, explicit `UNFROZEN` pins & blockers); preserved `NO_WORKER_ADAPTER_CONFIGURED` on live CLI without adapter. | **PASS** | `scripts/god_trials/profiles/track_a_smoke.json`, `scripts/god_trials/cli.py`, `docs/grace-integration/STAGED_TRIAL_PROPOSAL.md` |
| WP10 / WP12 / Receipts / Track F | Added in `4524fff0` without altering production architecture or GRACE schemas. | `qualify_evaluator()` (3×/3×/1× → `BLOCKED` on inconsistency), WP12 `UNKNOWN` accounting, `CandidateVerificationLedger`, and `track-f-httpx-timeout-v027` plan. | **PASS** | `scripts/god_trials/evaluators.py`, `metrics.py`, `verification.py`, `profiles/track_f_oracle.json` |

## 4. Independent Carbon Medium Review & Merge Gate

- **Prior `CARBON_REVIEW.md` identity**: Executed by an `inherit` (Gemini 4 Neon Medium) subagent; preserved honestly and **never** credited as Carbon Medium.
- **Current Independent Review Verdict**: **`PENDING_CARBON_REVIEW`** — `invoke_subagent` in this runtime exposes only `inherit`/`flash_lite`/`flash`/`pro` with no verifiable Carbon Medium selector or runtime identity receipt.
- **Merge Gate Verdict**: **`HOLD`** *(do not report `READY_FOR_OWNER_MERGE` until verified Carbon Medium review completes on `4524fff0`)*.
- **Live-Trial Readiness**: **`DEFERRED_OWNER_APPROVAL` / `BLOCKED`** — tracked separately in Issue #22 (local-Qwen worker adapter + mandatory `qualify_evaluator()` & `CandidateVerificationLedger` runner gates + freezing `UNFROZEN` smoke pins).
