# WP7, WP0, PR #21 Corrective Pass & GPT-6.2 Blockers — Integration & Regression Test Report (`INTEGRATION_TEST_REPORT.md`)

- **Branch**: `feat/grace-context-provider`
- **STARTING_MAIN_SHA**: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
- **BASELINE_SHA**: `12b2218e8f1c4f0ecb5448a503416135a64dbc61`
- **CODE_COMPLETE_SHA**: `d154e08810cef8ec163b38e163a5b89fd4067aeb`
- **PRIOR_TESTED_SHA (GPT-6.2 reviewed code)**: `4524fff0143ad9772d8ccebdb50463122f9bda74`
- **FINAL_TESTED_SHA**: `cd100030a0d4f1bf18dec99ef73cbb80b8191e87`
- **GRACE_V020_SHA**: `1e3dd9a63a8f5e45c056219710f1855f447afbd9`
- **Test Runner**: `/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest` (Python 3.12.13, pytest 9.2.0)
- **Independent Review Provenance**: GPT-6.2 review ([PR #21 comment](https://github.com/pavlosuperhero/aider/pull/21#issuecomment-7578029624)) requested by owner as alternative to unavailable Carbon Medium; prior `CARBON_REVIEW.md` remains accurately credited to `inherit` (Gemini 4 Neon Medium).
- **Follow-Up Live Execution Issue**: https://github.com/pavlosuperhero/aider/issues/22
- **Dispatched Experimental Worker Sessions**: `0`

## 1. Observed Full-Suite Execution on `cd100030a0d4f1bf18dec99ef73cbb80b8191e87`

| Suite | Exact Command | Passed | Failed | Skipped | Duration | Receipt / Log Path |
|---|---|---:|---:|---:|---:|---|
| GPT-6.2 Fixes + Corrective + WP7 + `god_trials` | `PYTHONPATH=. /Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest -q tests/basic/test_grace_gpt62_fixes.py tests/basic/test_grace_pr21_corrective.py tests/basic/test_grace.py tests/basic/test_grace_composition.py tests/basic/test_god_trials.py` | 67 | 0 | 0 | 14.36s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/tasks/task-395.log` |
| Offline Profile & Registry Validation (9 profiles, 0 LLM calls) | `python3 -m scripts.god_trials validate` | PASS (9/9) | 0 | 0 | <1s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/tasks/task-395.log` |
| Real Pinned GRACE `v0.2.0` CLI Contract | `PYTHONPATH=. /Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest -v tests/basic/test_grace_cli_contract.py` | 6 | 0 | 0 | 1.23s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/steps/389/output.txt` |
| Existing DAEDAL Regression Suites (9 suites) | `PYTHONPATH=. /Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest -q tests/basic/test_oracle.py tests/basic/test_oracle_integration.py tests/basic/test_tdd.py tests/basic/test_test_output_context.py tests/basic/test_local_callers.py tests/basic/test_caller_audit.py tests/basic/test_edit_file_mentions.py tests/basic/test_edit_flow_verification.py tests/basic/test_project_facts.py` | 384 | 0 | 0 | 96.26s | `brain/fafd6078-7c75-4fbb-af98-a0d1a523d6f5/.system_generated/tasks/task-390.log` |
| **Observed Total (`cd100030`)** | | **457** | **0** | **0** | | **0 live LLM calls** |

*(Note: `test_grace_cli_contract.py` and the 9 existing DAEDAL regression suites ran on `9baaa661`, which has identical production code to `cd100030`; `cd100030` only updated `tight_budget` in `test_grace_pr21_corrective.py` to include `examples`.)*

## 2. GPT-6.2 Two P1 Merge Blockers — Before (`4524fff0`) vs After (`cd100030`)

| GPT-6.2 Finding | Behavior on `4524fff0` (Before) | Resolution on `cd100030` (After) | Regression Test | Observed Result |
|---|---|---|---|---|
| **P1-A: Final outbound context budget incomplete** | **FAIL** on `4524fff0` (`3 failed in 2.88s` in detached worktree): `ContextBudgetLedger` omitted ordinary `readonly_files`, `examples`, and post-composition `reminder`/`cache` formatting, allowing over-limit dispatch under affirmative `yes=True` confirmation. | Added `readonly_files`, `examples`, `reminder`, and `final_outbound_tokens` to `ContextBudgetLedger`; `format_messages()` measures `chunks.all_messages()` after reminder insertion and cache formatting, distinguishes `runtime_counter` / `char_estimate` / `unavailable`, drops trailing `chunks.reminder` if needed, and sets `budget_exceeded_by_mandatory=True` so `send_message()` aborts before `check_tokens()`/`send()` even when `yes=True`. Disabled path (`--no-grace`) unchanged. | `test_gpt62_p1_final_outbound_budget_includes_readonly_examples_and_reminder_and_blocks_overflow`, `test_gpt62_p1_estimate_mode_and_disabled_path_compatibility` | **PASS** (`3 passed in 4.56s` on `cd100030`) |
| **P1-B: Required Oracle context silently shed** | **FAIL** on `4524fff0`: combined shedding dropped `oracle_context` regardless of `require_search=True` or `fail_open=False`, while Oracle's strict policy/session state still assumed foundations/catalog were loaded. | `apply_combined_context_budget(..., oracle_mandatory=...)` and `base_coder.py` preserve required Oracle context (`require_search=True` or `fail_open=False`), shedding genuinely optional GRACE/`repo_map`/non-test `done` history first and aborting before provider dispatch if mandatory context still overflows. Optional fail-open Oracle (`require_search=False, fail_open=True`) retains existing shedding behavior. | `test_gpt62_p1_required_oracle_preserved_or_aborts_while_optional_oracle_sheds` | **PASS** |

## 3. Remaining Known Limitations & Scope Boundaries

- **Issue #22 (Sole Follow-Up for Live Execution)**: Local-Qwen live worker adapter, mandatory `qualify_evaluator()` and `CandidateVerificationLedger` gates wired into the live runner, evaluator-scoped `PASS` and later-`FAIL`-supersedes-`PASS` regression cases, and freezing `UNFROZEN` live experiment pins remain strictly out of PR #21.
- **Live Inference**: `0` experimental worker sessions, `0` Qwen smokes, `0` live inference calls.
- **Final Gate Status**: **`READY_FOR_FINAL_OWNER_REVIEW`** (owner will run focused verification of these two corrections before deciding on merge).
