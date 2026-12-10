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
- **Offline Regression Suites Observed**:
  - Issue #22 / GOD / GRACE / GPT-6.2 suite (`test_issue22_live_qwen_readiness.py`, `test_grace_gpt62_fixes.py`, `test_grace_pr21_corrective.py`, `test_grace.py`, `test_grace_composition.py`, `test_god_trials.py`): **77/77 passed** + `scripts.god_trials validate` **PASS** (`live_inference_calls: 0`).
  - Real pinned GRACE `v0.2.0` CLI contract (`test_grace_cli_contract.py`): **6/6 passed**.
  - 9 DAEDAL regression suites (`test_test_output_context.py`, `test_oracle.py`, `test_oracle_integration.py`, `test_tdd.py`, `test_tdd_integration.py`, `test_local_callers.py`, `test_caller_audit.py`, `test_edit_file_mentions.py`, `test_project_facts.py`): **377/377 passed**.
  - Bounded offline investigation of `test_edit_flow_verification.py`: **25/25 non-architect tests passed**; **1 pre-existing offline-isolation failure** (`test_non_editing_coders_do_not_apply_edits_and_reflect_on_mentions[architect]`, untouched since `12b2218e` on `main`). Stack trace under 15s `SIGALRM` confirmed that `make_coder(..., edit_format="architect")` mocks `coder.send` on the outer `ArchitectCoder` but not on the inner `editor_coder` spawned by `architect_coder.reply_completed()`, causing an unmocked `litellm.completion` call to `https://api.openai.com/v1` and exponential `time.sleep(retry_delay)` in offline mode. Explicitly **not** counted as PASS; confirmed pre-existing infrastructure/test-isolation defect, not a PR #23 regression.

## 2. Observed Local Serving Environment (Non-Generative Probe, 0 Inference Calls)

Recorded in `docs/issue-22/QWEN_PROVENANCE_OBSERVED.json` (not copied from the template `QWEN_BASELINE.json`):
- **Hardware**: `Apple M5 Pro`, `48 GB` unified memory (`51,539,607,552` bytes), `macOS 27.2.1 (26B131)`
- **Serving Engine**: `LM Studio` (`lms` CLI commit `138dcff`, `llama.cpp` backend)
- **Endpoint**: `http://127.0.0.1:1234/v1` (GET `/v1/models` **REACHABLE**)
- **Loaded Model**: `qwen/qwen3.6-35b-a3b` (`qwen/qwen3.6-35b-a3b@q4_k_m`, GGUF `qwen35moe`, `Q4_K_M` 4-bit, `22,069,769,172` bytes, loaded `maxContextLength: 262,144`, experiment cap `32,768`, server `parallel: 4`, runner `concurrency: 1`)
- **Cloud Fallback**: `false` (fail-closed `BLOCKED_LOCAL_QWEN` on any non-local host)
- **Oracle Endpoint**: `http://127.0.0.1:8742/sources` (**REACHABLE**, `276` indexed documents)

## 3. End-to-End CLI Runner Wiring & Mandatory Gates

1. **Real CLI Execution Path (`scripts/god_trials/cli.py`, `scripts/god_trials/qwen_worker.py`)**:
   - `_build_cli_qwen_adapter()` wires `LocalQwenWorkerAdapter` directly into `god_cli.main(["run"|"resume", ...])`.
   - Worker subprocesses launch the **pinned integrated DAEDAL runtime** (`sys.path.insert(0, runner_root)` + `PYTHONPATH`), never the pre-integration `aider/` inside the task snapshot.
   - `resolve_frozen_task_spec()` resolves the frozen `prompt` and `editable_files` from `profile.task_corpus["task_specs"][task_id]` and fails closed (`TASK_SPEC_MISSING`) if absent.
2. **Experimental Treatment Integrity (`scripts/god_trials/qwen_worker.py`, `scripts/god_trials/isolation.py`)**:
   - Scrubbed single-commit snapshots strip `memory/`.
   - `provision_readonly_grace_bank()` copies `memory/facts.jsonl`, `memory/episodes.jsonl`, and `memory/store.jsonl` into an isolated read-only directory (`chmod 0o444`/`0o555`), verifies its SHA-256 against `profile.grace_bank_digest` (fails closed on mismatch), and mounts it read-only **ONLY for `GRACE` and `GOD` arms**.
   - `BASELINE` and `ORACLE` receive no provisioned bank and their Seatbelt profiles deny access to it.
   - `delivery_receipts.json` records observed Oracle and GRACE delivery signals rather than only enabled CLI flags.
3. **Final Experimental Factor Isolation Gate (`scripts/god_trials/schema.py`, `scripts/god_trials/qwen_worker.py`, `scripts/god_trials/profiles/track_a_smoke.json`)**:
   - **All 5 unrelated experimental DAEDAL components explicitly disabled in every Track A arm** (enforced by both schema validation and effective runtime config verification):
     - Legacy Project Facts (`--no-facts`, `facts=False`)
     - Local Callers / AST / Cymbal (`--no-local-callers`, `local_callers=False`)
     - ReadRange (`--no-local-callers-read-range`, `local_callers_read_range=False`)
     - Caller Contract (`--local-callers-mode passive`) and Caller Audit (`--no-local-callers-audit`, `local_callers_audit=False`)
     - TDD (`--no-tdd`, `tdd=False`)
   - **Identical frozen `runtime_config` across all 4 arms**: `map_tokens=1024`, `map_refresh="manual"`, `edit_format="diff"`, `auto_test=False`, `auto_lint=False`, `auto_commits=False`, `dirty_commits=False`, `auto_add_file_mentions=False`, `detect_urls=False`, `suggest_shell_commands=False`, `restore_chat_history=False`, `max_reflections=3`, `max_chat_history_tokens=4096`, `oracle_max_context_tokens=4096`, `grace_max_context_chars=1800`, `cache_prompts=False`, `cache_keepalive_pings=0`, plus identical independent evaluator (`track-a-smoke-deterministic-eval-v1`).
   - **Environment & config hygiene**: `build_sanitized_worker_env()` strips all host `AIDER_*`, `OPENAI_*`, `ANTHROPIC_*`, `GEMINI_*`, `ORACLE_*`, `GRACE_*`, `LITELLM_*`, proxy, and `XDG_CONFIG_HOME` variables; isolates `HOME`/`XDG_CONFIG_HOME` to a per-slot clean directory with empty read-only `--config` and `--env-file`; and `strip_inherited_workspace_dotfiles()` removes `.aider.conf.yml`, `.aider.model.settings.yml`, `.aider.model.metadata.json`, and `.env` from the workspace.
   - **True effective runtime config verification**: `verify_effective_runtime_config()` runs `aider.args.get_parser` under the exact sanitized env and workspace cwd before worker dispatch, fails closed (`EFFECTIVE_RUNTIME_CONFIG_MISMATCH`) on any divergence or env contamination, and writes `effective_runtime_config.json` (with SHA-256 digest linked in `delivery_receipts.json`).
   - **Track G preservation & prerequisite alignment (`scripts/god_trials/profiles/track_g_local_context.json`)**: All 5 production components remain intact in `aider/`. Track G arms align with runtime prerequisites in `aider/coders/base_coder.py`: `READ_RANGE`, `CALLER_CONTRACT`, and `CALLER_AUDIT` enable their prerequisite `local_callers=True` (`builtin`) as incremental combinations over `CALLERS_BUILTIN`.
4. **Mandatory Acceptance Gates (`scripts/god_trials/cli.py`, `scripts/god_trials/evaluators_track_a_smoke.py`, `scripts/god_trials/verification.py`)**:
   - `_auto_qualify_if_configured()` verifies `evaluator_digest` and executes WP10 3×/3×/1× qualification against **real materialized scrubbed snapshots** (`build_scrubbed_snapshot` on `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`) automatically before dispatch.
   - `_enforce_receipt_gate_on_metrics()` requires a valid independent `PASS` receipt in `CandidateVerificationLedger` (checking `candidate_digest`, `evaluator_id`, `evaluator_version`, and later independent `FAIL` supersession with both receipts preserved) before any slot can be accepted.
   - **Preserved Evidence, `AIDER_TRIAL_USAGE=1` Aggregation & Supported Model Settings (`scripts/god_trials/qwen_worker.py`, `scripts/god_trials/cli.py`, `scripts/god_trials/metrics.py`)**:
     - Exports `AIDER_TRIAL_USAGE=1` and aggregates exact per-message `Trial usage: editor/audit` telemetry across multi-message repair loops without double-counting (Aider resets message counters after `show_usage_report()`); never uses the first or last human-readable `Tokens:` line as session usage; distinguishes `server_reported_exact`, `partial_unknown`, `human_summary_estimate` (cache fields), and `UNKNOWN`.
     - Applies sampling (`temperature`, `top_p`, `max_tokens`), `seed`, and `context_limit` (`max_input_tokens`, `max_output_tokens`) via supported read-only `--model-settings-file` and `--model-metadata-file` (removing unconsumed `AIDER_TRIAL_*` sampling env vars) and verifies effective completion parameters through `aider.models.Model` in `effective_runtime_config.json`.
     - Fails closed (`SEATBELT_UNAVAILABLE`) if required `sandbox-exec` is unavailable; automatically resolves `profile.model_profile` (`QWEN_PROVENANCE_OBSERVED.json`) and rejects fallback to the old `QWEN_BASELINE.json` template (`OBSERVED_QWEN_PROFILE_REQUIRED`).
     - Aborts remaining slots immediately on infrastructure failures (`ABORTED_INFRA_FAILURE`, exit code `2`), recording the failed slot as `FAILED` (never `COMPLETED`) and leaving remaining slots `PENDING`.
     - Every slot preserves `worker_stdout.txt`, `worker_stderr.txt`, `candidate.patch`, `effective_runtime_config.json`, `captured_http_requests.jsonl`, `treatment_delivery_verification.json`, `delivery_receipts.json`, and `eval_receipt.json`.
6. **Mandatory Smoke Acceptance — Actual Model Request Verification (`scripts/god_trials/http_capture.py`, `scripts/god_trials/qwen_worker.py`, `scripts/god_trials/profiles/track_a_smoke.json`)**:
   - `LocalHttpCaptureProxy` captures every actual `POST /v1/chat/completions` payload sent to local Qwen and every raw HTTP response `usage` dict (`captured_http_requests.jsonl`), preserving canonical `request_sha256`, per-message `(index, role, char_len, sha256)`, and raw server usage fields separately from Aider estimates (missing server usage remains `UNKNOWN`).
   - `track_a_smoke.json` pre-registers `expected_treatment_evidence` (`expected_grace_envelope: "<grace_memory"`, `expected_grace_record_ids: ["F-SMOKE-POS-01"]`, `expected_grace_content_markers: ["TRIAL-ONLY POSITIVE CONTROL", "preserve existing cmd_test return semantics"]`, `expected_withheld_grace_record_ids: ["F-032"]`, `expected_oracle_markers: ["<oracle_catalog>", "astroid-guide"]`, and `forbidden_unintended_markers` for Legacy Facts, Local Callers, Caller Contract, Caller Audit, ReadRange, and TDD).
   - `verify_captured_http_requests()` checks GRACE record IDs and content snippets **inside** `<grace_memory>...</grace_memory>`, verifies negative-control `F-032` remains absent from `<grace_memory>`, checks Oracle markers **inside** `<oracle_catalog>` / `<oracle_evidence>`, checks absence in control arms, non-duplication of GRACE packets, and absence of unintended context injection; missing expected evidence marks `treatment_delivery: "NOT_VERIFIED"` **even when the candidate patch passes**.
   - When HTTP capture is active and server HTTP `usage` is missing, aggregate server usage remains `UNKNOWN` while Aider telemetry/estimates are preserved separately in `delivery_receipts.json`.
   - Reports three separate verdicts per slot: `infrastructure_correctness` (`PASS`/`FAIL`), `treatment_delivery` (`VERIFIED`/`NOT_VERIFIED`), and `patch_acceptance` (`ACCEPTED`/`REJECTED`/`NOT_EVALUATED`), with explicit `smoke_interpretation_guard` forbidding inference of token savings or component effectiveness from this four-slot smoke.
   - **Verified positive + negative GRACE governance on real scrubbed snapshot `4e34b9c5` (0 inference calls)**:
     - Isolated trial-only bank (`scripts/god_trials/fixtures/track_a_smoke_bank/memory/`, `grace_bank_digest: sha256:775f01a1356c2a42535c3df1263f6a33e31f5797375bc0f838a4baeed66c52b8`) leaves canonical engineering `memory/` untouched.
     - Real pinned GRACE `v0.2.0` (`query --response-schema 3`) against the actual materialized scrubbed snapshot `4e34b9c5` confirmed: `selected: ['F-SMOKE-POS-01']` (positively admitted, bound to snapshot `aider/commands.py` SHA-256 `3db071f1...`) AND `withheld: [('F-032', 'digest_mismatch:aider/commands.py', 'mismatch')]` (preserved negative governance control).

## 4. Frozen 4-Slot Track A Smoke Plan (For Owner Approval — Do Not Execute Yet)

- **Profile**: `scripts/god_trials/profiles/track_a_smoke.json` (`unfrozen_pins: []`, `blockers: []`, `ready_for_authorized_run: true`, `status: "DEFERRED_OWNER_APPROVAL"`)
- **Task**: `track-a-smoke-task-01` (`bound_command_output` in `aider/commands.py`, frozen prompt + editable scope)
- **Arms (`4` slots total)**: `BASELINE`, `ORACLE`, `GRACE` (`early`), `GOD` (`early`); all unrelated experimental components explicitly disabled; `concurrency = 1`, `300` seconds/slot (`1,200` seconds total), `max_reflections = 3`
- **Pinned Revisions & Digests**:
  - `daedal_runner_revision`: `2a848a27b298279032acbe92da2e81a21d838210`
  - `worker_task_snapshot_rev`: `4e34b9c53c6570446aaadcc0e233d8c7591ee3e1`
  - `grace_revision`: `v0.2.0@1e3dd9a63a8f5e45c056219710f1855f447afbd9`
  - `grace_bank_digest`: `sha256:775f01a1356c2a42535c3df1263f6a33e31f5797375bc0f838a4baeed66c52b8` (`scripts/god_trials/fixtures/track_a_smoke_bank`)
  - `oracle_revision`: `832d503e5e59eb0d325eaf06ac3c37fe65b703d5` (`oracle-local-catalog-276docs`)
  - `evaluator`: `scripts/god_trials/evaluators_track_a_smoke.py` (`sha256:cada799c9cf610c265b5c357cc742ae3104f998b374875b7b6cc3a793fa20f56`) — **WP10 3×/3×/1× real-snapshot qualification: `QUALIFIED` (7/7 isolated scrubbed snapshots)**
  - `model_profile`: `docs/issue-22/QWEN_PROVENANCE_OBSERVED.json` (`config_digest: 77532a5120a7a6b536a1ea0ed55ec17a030c0a8ff1a476e31980ceca52a82f91`)

**HARD STOP**: Zero live experimental inference calls executed. Awaiting owner review of PR #23 and explicit authorization before dispatching the 4-slot Track A smoke.
