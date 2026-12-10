# WP7 & WP0 — Integration & Regression Test Report (`INTEGRATION_TEST_REPORT.md`)

- **Branch**: `feat/grace-context-provider`
- **STARTING_MAIN_SHA**: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
- **BASELINE_SHA**: `12b2218e8f1c4f0ecb5448a503416135a64dbc61`
- **CODE_COMPLETE_SHA**: `d154e08810cef8ec163b38e163a5b89fd4067aeb`
- **GRACE_V020_SHA**: `1e3dd9a63a8f5e45c056219710f1855f447afbd9`
- **Test Runner**: `/Users/Pavlo_Fabuliak/Documents/Personal/aider/.venv/bin/pytest` (Python 3.12.13, pytest 9.2.0)
- **Dispatched Experimental Worker Sessions**: `0`

## Summary Table

| Suite | Command | Result | LLM Calls |
|---|---|---|---|
| WP7 Unit & Composition (all 33 cases) | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace.py tests/basic/test_grace_composition.py` | **44 passed** | 0 |
| Real Pinned GRACE `v0.2.0` CLI Contract | `PYTHONPATH=. .venv/bin/pytest -v tests/basic/test_grace_cli_contract.py` | **6 passed** | 0 |
| Unified `god_trials` Offline Safety & Methodology | `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_god_trials.py` | **11 passed** | 0 |
| Existing DAEDAL Regression Suites (`WP0-REGR`) | `.venv/bin/pytest -q tests/basic/test_oracle.py tests/basic/test_oracle_integration.py tests/basic/test_tdd.py tests/basic/test_test_output_context.py tests/basic/test_local_callers.py tests/basic/test_caller_audit.py tests/basic/test_edit_file_mentions.py tests/basic/test_edit_flow_verification.py tests/basic/test_project_facts.py` | **384 passed** (after fixing `test_caller_audit.py:576` lambda for `#10` `inject` kwarg) | 0 |
| Offline CLI Profile & Registry Validation | `python3 -m scripts.god_trials validate` | **PASS** (8/8 tracks A–H, 10 historical runs, Qwen baseline `DEFERRED_OWNER_APPROVAL`) | 0 |

**Total Automated Tests Passed**: **445 passed, 0 failed**.

## Defect Found & Resolved During Phase 2

- **Defect**: `tests/basic/test_caller_audit.py::test_failed_checks_leave_edit_uncommitted[test]` failed with `TypeError: <lambda>() got an unexpected keyword argument 'inject'` because the monkeypatched `cmd_test` lambda did not accept `**kw` introduced by `#10` (`bf25a4e1` / `12b2218e`).
- **Fix**: Updated `tests/basic/test_caller_audit.py:576` to `lambda cmd, **kw: "test failure"`.
- **Re-verification**: `tests/basic/test_caller_audit.py -k test_failed_checks_leave_edit_uncommitted` → **2 passed**.

## WP7 33-Case Traceability

All 33 required `WP7` scenarios are explicitly mapped and passing:
- `(1)`–`(4)`, `(23)`–`(24)`, `(28)`–`(31)` in `tests/basic/test_grace_composition.py` (10 tests)
- `(5)`–`(22)`, `(25)`–`(27)`, `(32)`–`(33)` in `tests/basic/test_grace.py` (34 parametrized tests)
- Real subprocess contract tests against GRACE `v0.2.0` (`1e3dd9a6`) in `tests/basic/test_grace_cli_contract.py` (6 tests)
