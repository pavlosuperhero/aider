# WP0 — Baseline Audit & Stabilization Report (`BASELINE_REPORT.md`)

- **Repository**: `pavlosuperhero/aider` (DAEDAL)
- **Branch**: `feat/grace-context-provider`
- **STARTING_MAIN_SHA**: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1` (Merge PR #17)
- **BASELINE_SHA**: `12b2218e8f1c4f0ecb5448a503416135a64dbc61`
- **Tracking Issue**: https://github.com/pavlosuperhero/aider/issues/19
- **Related Issues**: `#18`, `#10`, `#13`

## 1. Obsolete-Debt & Merge Audit Against `main` (`4e34b9c5`)

Inspection of `4e34b9c5` vs `feat/issue-5-b1-d1` revealed that PR #17 merged `fcf1b069` prior to two stabilization commits on `feat/issue-5-b1-d1`:
1. `f9f65319` (`test: isolate command tests from user-level aider config`) — not yet on `main`.
2. `bf25a4e1` (`fix: bound and de-duplicate failing test output in model context (#10)`) — not yet on `main`.

Both commits were cleanly cherry-picked onto `feat/grace-context-provider` as separate WP0 baseline commits before any GRACE integration code:
- `40e2b3a8` — `test: isolate command tests from user-level aider config`
- `12b2218e` — `fix: bound and de-duplicate failing test output in model context (#10)` (**`BASELINE_SHA`**)

## 2. `#10` Bounded & Deduplicated Test Output Verification

| Requirement | Status on `BASELINE_SHA` (`12b2218e`) | Code Evidence |
|---|---|---|
| Single reflection injection on `--auto-test` | `IMPLEMENTED` (verified in Phase 2) | `aider/coders/base_coder.py`: `cmd_test(self.test_cmd, inject=False)` |
| Bounded command output with head+tail & omission marker | `IMPLEMENTED` (verified in Phase 2) | `aider/commands.py`: `bound_command_output(..., limit=MAX_COMMAND_OUTPUT_CHARS=8000)` |
| Full raw terminal output & `TestRunObservation` hooks preserved | `IMPLEMENTED` (verified in Phase 2) | `aider/commands.py`: `run_cmd` prints full output & calls `handle_test_result_hooks` with `TestRunObservation.create(...)` |
| Interactive `/test` and `/run` semantics preserved | `IMPLEMENTED` (verified in Phase 2) | `cmd_test(..., inject=True)` and `cmd_run(..., inject=True)` default unchanged |
| Deterministic unit tests | `IMPLEMENTED` (executed in Phase 2) | `tests/basic/test_test_output_context.py` |

## 3. `#18` P0 Invariants Reconciliation

| `#18` P0 Item | Status | Notes |
|---|---|---|
| `#10` test output bounding & deduplication | Cherry-picked into `BASELINE_SHA` (`12b2218e`) | Regression suite executed in Phase 2 |
| Commit/test/audit ordering, candidate snapshot binding, declined retries, scope & proposal capture | `ALREADY_RESOLVED` on `4e34b9c5` (`b2f44994` / `fcf1b069`) | Regression suites (`test_edit_file_mentions.py`, `test_edit_flow_verification.py`, `test_caller_audit.py`, `test_tdd.py`) scheduled for Phase 2 |
| Oracle, local-callers, Cymbal, ReadRange, Project Facts opt-in defaults | `ALREADY_RESOLVED` on `4e34b9c5` | Regression suites scheduled for Phase 2 |
| Local-Qwen baseline freeze (`#18` P1) | `DEFERRED_OWNER_APPROVAL` (static provenance schema frozen in `QWEN_BASELINE.json`) | Zero live inference sessions permitted in this assignment |
