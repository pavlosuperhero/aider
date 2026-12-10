# WP7, WP0 & PR #21 Corrective Pass — Integration & Regression Test Report (`INTEGRATION_TEST_REPORT.md`)

- **Branch**: `feat/grace-context-provider`
- **STARTING_MAIN_SHA**: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
- **BASELINE_SHA**: `12b2218e8f1c4f0ecb5448a503416135a64dbc61`
- **CODE_COMPLETE_SHA**: `d154e08810cef8ec163b38e163a5b89fd4067aeb`
- **PRIOR_REVIEWED_SHA**: `f37f60f71e0d7588dbe9790c2cf972601a5146f2`
- **TESTED_CORRECTIVE_SHA**: `ff3d5389df320f7eccd9afbe66f7460f8d82d0c2`
- **GRACE_V020_SHA**: `1e3dd9a63a8f5e45c056219710f1855f447afbd9`
- **Test Runner**: `/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest` (Python 3.12.13, pytest 9.2.0)
- **Dispatched Experimental Worker Sessions**: `0`

## 1. Fresh Suite Results on `ff3d5389df320f7eccd9afbe66f7460f8d82d0c2`

| Suite | Command | Passed | Failed | Skipped | LLM Calls |
|---|---|---:|---:|---:|---:|
| PR #21 Captured-Request Corrective (`P0.1`–`P0.4` & Track A Smoke) | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace_pr21_corrective.py` | 4 | 0 | 0 | 0 |
| WP7 Unit + WP15 Hardening | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace.py` | 35 | 0 | 0 | 0 |
| WP7 Composition | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace_composition.py` | 10 | 0 | 0 | 0 |
| Unified `god_trials` Offline Safety & Methodology | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_god_trials.py` | 11 | 0 | 0 | 0 |
| Real Pinned GRACE `v0.2.0` CLI Contract | `PYTHONPATH=. .venv/bin/pytest -v tests/basic/test_grace_cli_contract.py` | 6 | 0 | 0 | 0 |
| Existing DAEDAL Regression Suites (9 suites) | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_oracle.py tests/basic/test_oracle_integration.py tests/basic/test_tdd.py tests/basic/test_test_output_context.py tests/basic/test_local_callers.py tests/basic/test_caller_audit.py tests/basic/test_edit_file_mentions.py tests/basic/test_edit_flow_verification.py tests/basic/test_project_facts.py` | 384 | 0 | 0 | 0 |
| **Total** | | **450** | **0** | **0** | **0** |

## 2. Historical `445` vs `446` Count Reconciliation

- `445` was written in the initial `INTEGRATION_TEST_REPORT.md` prior to `WP15` hardening (`34` in `test_grace.py` + `10` in `test_grace_composition.py` + `6` in `test_grace_cli_contract.py` + `11` in `test_god_trials.py` + `384` existing DAEDAL regressions = `445`).
- `WP15` hardening added 1 regression test (`test_wp15_hardening_attribute_quote_escaping_and_lifecycle_fail_closed` in `tests/basic/test_grace.py`), raising the total from `445` to `446` (`35 + 10 + 6 + 11 + 384 = 446`).
- This corrective pass added 4 captured-request tests in `tests/basic/test_grace_pr21_corrective.py`, raising the fresh verified total from `446` to **`450`**.

## 3. Before / After Corrective Findings Table (`f37f60f7` → `ff3d5389`)

| Finding | Reviewed Behavior on `f37f60f7` (Before) | Fix / Disposition on `ff3d5389` (After) | Test Command | Observed Result | Evidence Path |
|---|---|---|---|---|---|
| `P0.1` Freshness at delivery | `test_p0_1` **FAILED** on `f37f60f7`: mutating already-dirty `src/service.py` bytes left `git status --porcelain` unchanged, so stale `F-DIRTY-1` was still delivered in `outbound_2`. | `compute_worktree_fingerprint()` now hashes bytes of dirty tracked files and cited `sources[].path` (using `rstrip("\r\n")` so porcelain leading spaces stay intact); `GraceSession.context_messages()` calls `revalidate_before_delivery()` before returning context. | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace_pr21_corrective.py -k p0_1` | **PASS** on `ff3d5389` (`FAIL` on `f37f60f7`) | `aider/grace.py`, `tests/basic/test_grace_pr21_corrective.py` |
| `P0.2` EVENT delivery once | `test_p0_2` **FAILED** on `f37f60f7`: `assert len(cont_envelopes) == 1` saw `2` `<grace_memory>` blocks (duplicated in `readonly_files` and continuation prompt), plus stale carry-over on new user turn. | `GraceSession.context_messages()` is sole owner of rendering `<grace_memory>`; `GraceActivationAdapter` continuations no longer duplicate packet bytes; `get_oracle_message()` calls `clear_turn_context()` on fresh user turns in `event` mode. | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace_pr21_corrective.py -k p0_2` | **PASS** on `ff3d5389` (`FAIL` on `f37f60f7`) | `aider/grace.py`, `aider/coders/base_coder.py`, `tests/basic/test_grace_pr21_corrective.py` |
| `P0.3` Combined budget enforcement | `test_p0_3` **FAILED** on `f37f60f7`: `local_callers`/`test_output` hardcoded to `0`, non-GRACE blocks not physically shed from `chunks`, receipts not updated post-shed, no mandatory-overflow abort. | `format_chat_chunks()` measures all real sections via runtime `token_count` (with conservative labeled `char_estimate` fallback), physically sheds GRACE (updating `GraceDeliveryReceipt`), Oracle, `repo_map`, and non-test `done` history, and `send_message()` aborts before `self.send()` on `budget_exceeded_by_mandatory`. | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace_pr21_corrective.py -k p0_3` | **PASS** on `ff3d5389` (`FAIL` on `f37f60f7`) | `aider/coders/base_coder.py`, `aider/grace.py`, `tests/basic/test_grace_pr21_corrective.py` |
| `P0.4` & Track A Smoke Plan | `test_p0_4` **FAILED** on `f37f60f7`: `track_a_smoke.json` missing; `STAGED_TRIAL_PROPOSAL.md` referenced 16-slot `track_a_factorial.json` and did not state live adapter absence. | Added `scripts/god_trials/profiles/track_a_smoke.json` (1 task, 4 arms, 4 slots, 300s/slot, `early` GRACE, distinct runner vs snapshot rev, explicit `UNFROZEN` pins & named `blockers`); `preflight` returns `BLOCKED_UNFROZEN_PINS` (`ready_for_authorized_run: false`); preserved `NO_WORKER_ADAPTER_CONFIGURED` on live CLI without adapter. | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace_pr21_corrective.py -k p0_4` | **PASS** on `ff3d5389` (`FAIL` on `f37f60f7`) | `scripts/god_trials/profiles/track_a_smoke.json`, `scripts/god_trials/cli.py`, `docs/grace-integration/STAGED_TRIAL_PROPOSAL.md` |

## 4. Independent Review Provenance

- Prior review in `docs/grace-integration/CARBON_REVIEW.md` was executed by an **`inherit` (Gemini 4 Neon Medium)** subagent (preserved honestly; **not** credited as Carbon Medium).
- Independent **Carbon Medium** review of `ff3d5389` is **`PENDING_CARBON_REVIEW`**: `invoke_subagent` in this runtime exposes only `inherit`/`flash_lite`/`flash`/`pro` without a verifiable Carbon Medium identity receipt.
