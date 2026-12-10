# DAEDAL #22 — Live Local-Qwen Execution Readiness Report

- **Primary Issue**: https://github.com/pavlosuperhero/aider/issues/22
- **Related Issues**: `#18`, `#10`, `#19` (closed), PR `#21` (merged at `2a848a27b298279032acbe92da2e81a21d838210`)
- **Branch**: `feat/issue-22-live-qwen-runner` (from `main` `2a848a27b298279032acbe92da2e81a21d838210`)
- **Experimental Worker Sessions Dispatched**: **`0`** *(hard stop before live inference)*

## 1. `#18` & `#10` Debt Reconciliation (Zero Inference)

- **`#10` Cumulative Before/After Measurement** (`tests/basic/test_issue22_live_qwen_readiness.py::test_issue10_cumulative_before_after_test_output_context_reduction`):
  - Measured across 3 consecutive failing test reflections on a `> 35,000`-character failing pytest log without inference.
  - Pre-`#10` (unbounded + duplicated in `cur_messages` and `reflected_message`): quadratic accumulation across 3 retries (`9×` raw log length).
  - Post-`#10` (`cmd_test(..., inject=False)` + `bound_command_output(..., MAX_COMMAND_OUTPUT_CHARS=8000)`): **`> 85%` cumulative context reduction**, `cur_messages` stays empty (`0` duplicates), decisive failure markers preserved, and `TestRunObservation` hooks receive full output.
- **`#18` P0 Regression Suites**: Reused verified evidence from merged PR #21 (`384/384` across 9 suites on `2a848a27`) and confirmed zero regressions across GRACE, GPT-6.2 budget/Oracle, CLI contract, and Issue #22 suites.

## 2. Observed Local Serving Environment (Non-Generative Probe, 0 Inference Calls)

Recorded in `docs/issue-22/QWEN_PROVENANCE_OBSERVED.json` (not copied from the template `QWEN_BASELINE.json`):
- **Hardware**: `Apple M5 Pro`, `48 GB` unified memory (`51,539,607,552` bytes), `macOS 27.2.1 (26B131)`
- **Serving Engine**: `LM Studio` (`lms` CLI commit `138dcff`, `llama.cpp` backend)
- **Endpoint**: `http://127.0.0.1:1234/v1` (GET `/v1/models` **REACHABLE**)
- **Loaded Model**: `qwen/qwen3.6-35b-a3b` (`qwen/qwen3.6-35b-a3b@q4_k_m`, GGUF `qwen35moe`, `Q4_K_M` 4-bit, `22,069,769,172` bytes, loaded `maxContextLength: 262,144`, experiment cap `32,768`, server `parallel: 4`, runner `concurrency: 1`)
- **Cloud Fallback**: `false` (fail-closed `BLOCKED_LOCAL_QWEN` on any non-local host)
- **Oracle Endpoint**: `http://127.0.0.1:8742/sources` (**REACHABLE**, `276` indexed documents)

## 3. Runner Gates & Local-Qwen Worker Adapter

- **`scripts/god_trials/qwen_worker.py`**: `LocalQwenWorkerAdapter` enforces local-only endpoints (`127.0.0.1`/`localhost`/`::1`), `concurrency = 1`, `cloud_fallback_allowed = False`, builds isolated scrubbed single-commit snapshots + Seatbelt profiles per slot, invokes arm-scoped `aider` CLI commands (`--no-facts`, `--grace --grace-mode early`, `--oracle`/`--no-oracle`), evaluates candidates via independent offline evaluator, and binds a `TestVerificationReceipt` to live `compute_candidate_digest(workspace)`.
- **`scripts/god_trials/verification.py`**: Enforces both required Issue #22 invariants:
  - **Case 1 (Evaluator Identity Scoping)**: A `PASS` from `evaluator-A` cannot satisfy `evaluator-B` (`UNVERIFIED_EVALUATOR_MISMATCH`).
  - **Case 2 (Later Independent FAIL Supersession)**: A later independent `FAIL` supersedes an earlier `PASS` for the same `(candidate_digest, evaluator_id)` (`UNVERIFIED_SUPERSEDED_BY_FAIL`) while preserving **both** receipts verbatim in `history`.
- **`scripts/god_trials/cli.py`**: Wires mandatory `qualify_evaluator()` pre-dispatch gate (`EVALUATOR_QUALIFICATION_BLOCKED` / `EVALUATOR_QUALIFICATION_REQUIRED`) and `CandidateVerificationLedger` post-slot receipt recording into `run_experiment()` and `resume_experiment()`, preserving non-redispatch on `resume`.

## 4. Frozen 4-Slot Track A Smoke Plan (For Owner Approval — Do Not Execute Yet)

- **Profile**: `scripts/god_trials/profiles/track_a_smoke.json` (`unfrozen_pins: []`, `blockers: []`, `ready_for_authorized_run: true`, `status: "DEFERRED_OWNER_APPROVAL"`)
- **Task**: `track-a-smoke-task-01` (`bound_command_output` in `aider/commands.py`)
- **Arms (`4` slots total)**: `BASELINE`, `ORACLE`, `GRACE` (`early`), `GOD` (`early`); all `--no-facts`, `concurrency = 1`, `300` seconds/slot (`1,200` seconds total)
- **Pinned Revisions & Digests**:
  - `daedal_runner_revision`: `2a848a27b298279032acbe92da2e81a21d838210`
  - `worker_task_snapshot_rev`: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
  - `grace_revision`: `v0.2.0@1e3dd9a63a8f5e45c056219710f1855f447afbd9`
  - `grace_bank_digest`: `sha256:53bf93a9f0ab89e4cd2bae72982c8ebe2b0d0ef1f3feaeeca96221ceb9018ee6`
  - `oracle_revision`: `832d503e5e59eb0d325eaf06ac3c37fe65b703d5` (`oracle-local-catalog-276docs`)
  - `evaluator`: `scripts/god_trials/evaluators_track_a_smoke.py` (`sha256:6ee341751d00bd588e238e6dd6840174f0476ae29d3f9f2d9e93831baf43485c`) — **WP10 3×/3×/1× qualification: `QUALIFIED` (7/7 isolated tempdir runs)**
  - `model_profile`: `docs/issue-22/QWEN_PROVENANCE_OBSERVED.json` (`config_digest: 77532a5120a7a6b536a1ea0ed55ec17a030c0a8ff1a476e31980ceca52a82f91`)

**HARD STOP**: Zero live experimental inference calls executed. Awaiting owner review of this PR and explicit authorization before dispatching the 4-slot Track A smoke.
