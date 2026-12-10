# DAEDAL #22 — Live Local-Qwen Execution Readiness Report

- **Primary Issue**: https://github.com/pavlosuperhero/aider/issues/22
- **PR**: https://github.com/pavlosuperhero/aider/pull/23
- **Related Issues**: `#18`, `#10`, `#19` (closed), PR `#21` (merged at `2a848a27b298279032acbe92da2e81a21d838210`)
- **Branch**: `feat/issue-22-live-qwen-runner` (from `main` `2a848a27b298279032acbe92da2e81a21d838210`)
- **Production `aider/` Diff**: `0` lines changed (production architecture frozen; all changes scoped to `scripts/god_trials/`, `docs/issue-22/`, `memory/facts.jsonl`, and `tests/basic/`)
- **Experimental Worker Sessions Dispatched**: **`0`** *(hard stop before live inference)*

## 1. `#18` & `#10` Debt Reconciliation (Zero Inference)

- **`#10` Cumulative Before/After Measurement** (`tests/basic/test_issue22_live_qwen_readiness.py::test_issue10_cumulative_before_after_test_output_context_reduction`):
  - Measured across 3 consecutive failing test reflections on a `> 35,000`-character failing pytest log without inference.
  - Pre-`#10` (unbounded + duplicated in `cur_messages` and `reflected_message`): quadratic accumulation across 3 retries (`9×` raw log length).
  - Post-`#10` (`cmd_test(..., inject=False)` + `bound_command_output(..., MAX_COMMAND_OUTPUT_CHARS=8000)`): **`> 85%` cumulative context reduction**, `cur_messages` stays empty (`0` duplicates), decisive failure markers preserved, and `TestRunObservation` hooks receive full output.
- **`#18` P0 Regression Suites**: Re-verified across 9 DAEDAL regression suites (`377/377` passed), 6 real GRACE `v0.2.0` CLI contract tests (`6/6` passed), and 74 GOD / GRACE / GPT-6.2 / Issue #22 offline tests (`74/74` passed) — **`457/457` observed offline passes** + `scripts.god_trials validate` PASS (`live_inference_calls: 0`).

## 2. Observed Local Serving Environment (Non-Generative Probe, 0 Inference Calls)

Recorded in `docs/issue-22/QWEN_PROVENANCE_OBSERVED.json` (not copied from the template `QWEN_BASELINE.json`):
- **Hardware**: `Apple M5 Pro`, `48 GB` unified memory (`51,539,607,552` bytes), `macOS 27.2.1 (26B131)`
- **Serving Engine**: `LM Studio` (`lms` CLI commit `138dcff`, `llama.cpp` backend)
- **Endpoint**: `http://127.0.0.1:1234/v1` (GET `/v1/models` **REACHABLE**)
- **Loaded Model**: `qwen/qwen3.6-35b-a3b` (`qwen/qwen3.6-35b-a3b@q4_k_m`, GGUF `qwen35moe`, `Q4_K_M` 4-bit, `22,069,769,172` bytes, loaded `maxContextLength: 262,144`, experiment cap `32,768`, server `parallel: 4`, runner `concurrency: 1`)
- **Cloud Fallback**: `false` (fail-closed `BLOCKED_LOCAL_QWEN` on any non-local host)
- **Oracle Endpoint**: `http://127.0.0.1:8742/sources` (**REACHABLE**, `276` indexed documents)

## 3. End-to-End CLI Runner Wiring & Mandatory Gates (Post-Review Corrective Pass)

All 5 review findings from `9f11afcf` (`HOLD_LIVE_EXECUTION`) are resolved and exercised through real `python3 -m scripts.god_trials run/resume` entry points:

1. **Real CLI Execution Path (`scripts/god_trials/cli.py`, `scripts/god_trials/qwen_worker.py`)**:
   - `_build_cli_qwen_adapter()` wires `LocalQwenWorkerAdapter` directly into `god_cli.main(["run"|"resume", ...])`.
   - Worker subprocesses launch the **pinned integrated DAEDAL runtime** (`sys.path.insert(0, runner_root)` + `PYTHONPATH` pointing to the integrated runner repo, never the pre-integration `aider/` inside the task snapshot).
   - `resolve_frozen_task_spec()` resolves the frozen `prompt` and `editable_files` from `profile.task_corpus["task_specs"][task_id]` and fails closed (`TASK_SPEC_MISSING`) if absent — never falls back to a generic task-ID prompt.
2. **Experimental Treatment Integrity (`scripts/god_trials/qwen_worker.py`, `scripts/god_trials/isolation.py`)**:
   - Scrubbed single-commit snapshots strip `memory/`.
   - `provision_readonly_grace_bank()` copies `memory/facts.jsonl`, `memory/episodes.jsonl`, and `memory/store.jsonl` into an isolated read-only directory (`chmod 0o444`/`0o555`), verifies its SHA-256 against `profile.grace_bank_digest` (fails closed on mismatch), and mounts it read-only **ONLY for `GRACE` and `GOD` arms**.
   - `BASELINE` and `ORACLE` receive no provisioned bank and their Seatbelt profiles deny access to it.
   - `delivery_receipts.json` records observed Oracle and GRACE delivery signals from actual worker output rather than merely enabled CLI flags.
3. **Isolation & Frozen Configuration (`scripts/god_trials/isolation.py`, `scripts/god_trials/qwen_worker.py`)**:
   - Seatbelt (`sandbox-exec`) is enforced on the real execution path with per-arm local-port allowlists (`1234` only for `BASELINE`/`GRACE`; `1234` + `8742` for `ORACLE`/`GOD`), denying private evaluators, other arms, and future repository history.
   - Frozen model parameters (`context_limit=32768`, `temperature=0.0`, `top_p=1.0`, `seed=42`, `max_reflections=3`, `timeout=300s`, `concurrency=1`) are applied and verified; missing/mismatched bank, evaluator, or snapshot digests fail closed.
4. **Mandatory Acceptance Gates (`scripts/god_trials/cli.py`, `scripts/god_trials/evaluators_track_a_smoke.py`, `scripts/god_trials/verification.py`)**:
   - `_auto_qualify_if_configured()` verifies `evaluator_digest` and executes WP10 3×/3×/1× qualification against **real materialized scrubbed snapshots** (`build_scrubbed_snapshot` on `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`) automatically before dispatch.
   - `_enforce_receipt_gate_on_metrics()` requires a valid independent `PASS` receipt in `CandidateVerificationLedger` (checking `candidate_digest`, `evaluator_id`, `evaluator_version`, and later independent `FAIL` supersession with both receipts preserved) before any slot can be accepted; missing receipts never yield accepted slots.
5. **Preserved Evidence & Honest Token Accounting (`scripts/god_trials/metrics.py`, `tests/basic/test_issue22_live_qwen_readiness.py`)**:
   - Every slot preserves `worker_stdout.txt`, `worker_stderr.txt`, `candidate.patch`, `delivery_receipts.json`, and `eval_receipt.json`.
   - Unknown token consumption is preserved as `"UNKNOWN"` across per-slot metrics and aggregates — never reported as `0`.
   - `test_real_cli_run_end_to_end_four_arms_and_fail_closed_gates` invokes real `god_cli.main(["run", ...])` substituting only `subprocess_runner`, verifying all 4 differentiated arms and fail-closed digest and missing-receipt gates.

## 4. Frozen 4-Slot Track A Smoke Plan (For Owner Approval — Do Not Execute Yet)

- **Profile**: `scripts/god_trials/profiles/track_a_smoke.json` (`unfrozen_pins: []`, `blockers: []`, `ready_for_authorized_run: true`, `status: "DEFERRED_OWNER_APPROVAL"`)
- **Task**: `track-a-smoke-task-01` (`bound_command_output` in `aider/commands.py`, frozen prompt + editable scope)
- **Arms (`4` slots total)**: `BASELINE`, `ORACLE`, `GRACE` (`early`), `GOD` (`early`); all `--no-facts`, `concurrency = 1`, `300` seconds/slot (`1,200` seconds total)
- **Pinned Revisions & Digests**:
  - `daedal_runner_revision`: `2a848a27b298279032acbe92da2e81a21d838210`
  - `worker_task_snapshot_rev`: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
  - `grace_revision`: `v0.2.0@1e3dd9a63a8f5e45c056219710f1855f447afbd9`
  - `grace_bank_digest`: `sha256:09f3c2e46d3ecefff36cdf4d9b61b4d691bfc13218fa96412e8922fde791acee`
  - `oracle_revision`: `832d503e5e59eb0d325eaf06ac3c37fe65b703d5` (`oracle-local-catalog-276docs`)
  - `evaluator`: `scripts/god_trials/evaluators_track_a_smoke.py` (`sha256:cada799c9cf610c265b5c357cc742ae3104f998b374875b7b6cc3a793fa20f56`) — **WP10 3×/3×/1× real-snapshot qualification: `QUALIFIED` (7/7 isolated scrubbed snapshots)**
  - `model_profile`: `docs/issue-22/QWEN_PROVENANCE_OBSERVED.json` (`config_digest: 77532a5120a7a6b536a1ea0ed55ec17a030c0a8ff1a476e31980ceca52a82f91`)

**HARD STOP**: Zero live experimental inference calls executed. Awaiting owner review of PR #23 and explicit authorization before dispatching the 4-slot Track A smoke.
