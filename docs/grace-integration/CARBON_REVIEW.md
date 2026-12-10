# WP15 — Independent Code & Test Review (`CARBON_REVIEW.md`)

- **Worktree**: `/Users/Pavlo_Fabuliak/Documents/Personal/aider/.worktrees/feat-grace-context-provider`
- **Base Commit**: `12b2218e8f1c4f0ecb5448a503416135a64dbc61`
- **Reviewed Scope**: `aider/args.py`, `aider/main.py`, `aider/coders/base_coder.py`, `aider/grace.py`, `aider/oracle.py` (diff check), `scripts/god_trials/{cli,schema,replay_transport,isolation,evaluators,qwen_profile,metrics,ledger,registry}.py`, `scripts/god_trials/profiles/track_a_factorial.json`, `docs/grace-integration/{INTEGRATION_TEST_REPORT.md,QWEN_BASELINE.json,EXPERIMENT_REGISTRY.jsonl}`, and `tests/basic/{test_grace,test_grace_composition,test_grace_cli_contract,test_god_trials}.py`.
- **Reviewer Model Identity**: `inherit` / Gemini 4 Neon Medium subagent (used because `pro` tier hit 429 quota on initial dispatch).
- **Independent Verification Run (Sandboxed)**:
  - `PYTHONPATH=. .venv/bin/pytest -q tests/basic/test_grace.py tests/basic/test_grace_composition.py tests/basic/test_grace_cli_contract.py tests/basic/test_god_trials.py` → **56 passed, 5 skipped** (the 5 skipped tests require the external pinned GRACE `v0.2.0` repo outside the sandbox workspace; `INTEGRATION_TEST_REPORT.md` records all 6 contract tests passing outside sandbox).
  - `PYTHONPATH=. python3 -m scripts.god_trials validate` → **PASS** (`valid: true`, 8/8 track profiles A–H, 10 historical registry runs, `qwen_baseline.status: DEFERRED_OWNER_APPROVAL`, `live_inference_calls: 0`).
  - `git diff 12b2218e..HEAD -- aider/oracle.py` → **0 lines changed**.
  - AST import audit of `aider/grace.py` and `aider/oracle.py` → **0 cross-imports**.

---

## Overall Verdict: `APPROVED`

Zero blocking defects were found across all 13 `WP15` review dimensions. Seven minor/hardening recommendations are documented below with exact `file:line` references for follow-up polish.

---

## Per-Dimension Audit Table

| # | Review Dimension | Verdict | Evidence & Citations |
|---|---|---|---|
| 1 | Module boundaries & dependency direction | `PASS` | AST audit confirms `aider/grace.py` imports only stdlib + lazy `aider.hooks` (`aider/grace.py:1478, 1569`); zero imports of `aider.oracle`, `memory_core`, or `scripts.god_trials`. `GraceTransport` Protocol (`aider/grace.py:418-446`) decouples `GraceSession` from `SubprocessGraceClient`. `FixedPacketReplayTransport` is strictly isolated in `scripts/god_trials/replay_transport.py:51-128`. |
| 2 | Existing Oracle behavior preservation | `PASS` | `git diff 12b2218e..HEAD -- aider/oracle.py` is empty. `aider/coders/base_coder.py:2345-2356` preserves `oracle_msgs + chunks.readonly_files` when `grace_provider` is `None`. Verified by `tests/basic/test_grace_composition.py:290-310` (`test_wp7_02_oracle_only_without_grace_unchanged`). |
| 3 | Disabled-path behavior (`--no-grace` default) | `PASS` | `--grace` defaults to `False` (`aider/args.py:127-132`). `aider/main.py:1373-1377` imports `aider.grace` only when `args.grace` is `True`. `aider/coders/base_coder.py:484-489, 1699-1704, 2350-2359` perform zero imports, zero subprocesses, and zero filesystem probes when `grace_provider` is `None` or disabled. Verified by `tests/basic/test_grace_composition.py:255-282`. |
| 4 | GRACE `v0.2.0` runtime contract compatibility | `PASS_WITH_MINOR` | `SubprocessGraceClient` enforces `shell=False` (`aider/grace.py:553`), `timeout=self.config.timeout_seconds` (`555`), stdout cap `max_stdout_bytes` (`565-568`), strict schema v2/v3 + exact version match (`655-663, 907-911`), typed errors (`68-89`), one-shot stale cache rebuild (`1305-1315`), and canonical JSONL immutability (`tests/basic/test_grace.py:943-968`, `test_grace_cli_contract.py:150-163`). See minor hardening items M4, M5. |
| 5 | Worktree & evidence isolation | `PASS_WITH_MINOR` | `cache_key` includes `os.path.abspath(repo_root)` and `compute_worktree_fingerprint` (`aider/grace.py:756-783, 1273-1283`), hashing `HEAD`, branch, dirty tracked files, and canonical file size/mtime/sha256. Subprocess `cwd` and `--repo` are pinned to `repo_root` (`625-626, 652`). Early mode falls back to `self.root` (`aider/coders/base_coder.py:1707`). See minor item M3 (`event` mode `grace_root` fallback when `repo is None`). |
| 6 | Freshness & governance trust boundaries | `PASS_WITH_MINOR` | `candidate_previews` are never promoted to admitted advice (`aider/grace.py:977, 1344, 1376`). Unconfirmed episodes (`None`, `""`, `"none"`, `"unconfirmed"`, `"unknown"`) are withheld (`963-974`). `applies_when_verified` vs `caller_asserted` are preserved distinctly (`833-838, 1063-1064`; `test_grace.py:577-600`). `<grace_memory>` neutralizes `<`/`>` tags (`123-125, 1056-1071`). Atomic transitive `must_link` grouping (`995-1053`) drops incomplete/oversized groups whole. See minor items M1, M2. |
| 7 | Hook ordering | `PASS` | `response_hooks` run `oracle_response_hook` (`aider/coders/base_coder.py:483`) and `CallerContractHook` (`528`) at `handle_response_hooks` (`2714`) prior to `edit_hooks` (`4009`). `GraceEditHook` and `GraceTestHook` are appended after caller/TDD hooks and deduplicated by type (`500-517`). Verified by `tests/basic/test_grace_composition.py:525-654` (`test_wp7_29`, `test_wp7_30`, `test_wp7_31`). |
| 8 | Context-budget enforcement | `PASS_WITH_MINOR` | Hard ceilings `MAX_RECORDS_CEILING = 3` and `MAX_CONTEXT_CHARS_CEILING = 1800` are enforced in `GraceConfig`, `GraceQueryRequest`, and `_select_records_within_budget` (`aider/grace.py:29-30, 173-183, 263-270, 1081-1116`). `apply_combined_context_budget` (`1659-1734`) sheds `must_link` groups atomically from tail first. See minor item M4 on `ContextBudgetLedger` post-shed accounting and non-GRACE chunk shedding in `base_coder.py:2387-2438`. |
| 9 | Trial harness isolation | `PASS` | `run_experiment` and `resume_experiment` (`scripts/god_trials/cli.py:155-307`) refuse with exit code `2` (`REFUSED_LIVE_INFERENCE_NOT_AUTHORIZED`) unless `--authorize-live-inference` is set, and also block on failed preflight or missing `worker_adapter`. `build_scrubbed_snapshot` (`scripts/god_trials/isolation.py:85-172`) exports single-commit `git archive` with `DEFAULT_SCRUBBED_PATHS` stripped. `generate_seatbelt_profile` (`179-259`) denies outbound network, evaluators, sibling worktrees, main repo `memory/`/`docs/`, brain, and skill roots. See minor note M6. |
| 10 | Evaluator validity | `PASS` | `validate_evaluator_spec` (`scripts/god_trials/evaluators.py:128-252`) enforces `deterministic=True`, `offline=True`, `>= 2` structurally distinct `dual_interface_solutions` (`expected_pass=True`), `>= 1` `historical_failure_mutations` (`expected_pass=False`), `>= 1` `negative_controls` (`expected_pass=False`), and `classify_edit_scope` (`78-113`) distinguishing `narrow_allowlist_suspects` from `genuine_scope_violations`. Verified by `tests/basic/test_god_trials.py:545-612`. See minor note M7. |
| 11 | Metric accounting | `PASS` | Three-tier DTOs (`CorrectnessMetrics`, `KnowledgePipelineMetrics`, `ResourceEfficiencyMetrics`, `SlotMetrics`) in `scripts/god_trials/metrics.py:22-193`. `thinking_tokens` is separate from `output_tokens` (`total_tokens = input + output + thinking` at `123-124`). `aggregate_cost_per_accepted_task` (`195-246`) includes all failed-slot resources in the numerator, keeps `monetary_cost_usd` as `None` when unavailable, and returns `None` (`"undefined"` in `aggregate_experiment_metrics` at `345-347`) when `accepted_count == 0`. |
| 12 | Reproducibility & recovery | `PASS` | `SlotLedger` (`scripts/god_trials/ledger.py:83-214`) uses append-only JSONL with `flush()` + `os.fsync()` + directory fsync and ignores truncated partial trailing lines on load (`97-99`). `can_dispatch` (`149-154`) and `transition` (`170-173`) strictly block re-dispatch of `LAUNCHED`/`COMPLETED` slots. `reconcile_for_resume` (`194-214`) separates pending/in-flight/completed/failed/unscorable. `generate_sha256_manifest` / `verify_sha256_manifest` (`217-270`) detect tampering and missing files. |
| 13 | Confounding between experimental arms | `PASS` | `detect_arm_confounding` (`scripts/god_trials/schema.py:225-292`) enforces single-factor isolation on Tracks A, E, and G, and rejects `legacy_facts=True` in Track A (`248-252`). `track_a_factorial.json` holds `legacy_facts: false` (`--no-facts`) across all 4 arms. `scripts/god_trials/registry.py:60-121` enforces separate `original_frozen_verdict` vs `post_hoc_rescore` and emits `DO NOT POOL` warnings across incompatible `pooling_group`, `model`, or `evaluator` entries (`EXPERIMENT_REGISTRY.jsonl`: 10 runs). |

---

## Blocking Defects

None.

---

## Minor / Hardening Recommendations

1. **M1 — Escape double quotes in XML record attributes (`aider/grace.py:123-125, 1058-1064`)**:
   `_neutralize_envelope_text` calls `html.escape(str(text), quote=False)`. While `<` and `>` are escaped (preventing `</grace_memory>` or `<system>` tag breakout), double quotes `"` in `record.id`, `lifecycle_status`, `eligibility_result`, or `confirmation_basis` are not escaped when interpolated into `id="..."` / `confirmation="..."` attributes. Use `escape(str(text), quote=True)` for attribute values.
2. **M2 — Defense-in-depth lifecycle check when `eligibility_result` is omitted (`aider/grace.py:830, 934-946`)**:
   `_parse_record` defaults missing `eligibility_result` / `eligibility` to `"current"` regardless of `lifecycle_status` (`status`). If an untrusted/malformed payload places a `status: "superseded"` or `"deprecated"` fact in `selected` without an `eligibility_result` field, `parse_grace_query_result` would admit it. Consider checking `lifecycle_status` against disallowed states when `eligibility_result` is absent.
3. **M3 — Event-mode `grace_root` fallback when `repo is None` (`aider/coders/base_coder.py:499`)**:
   In `Coder.__init__`, `grace_root = repo.root if repo is not None else None` omits the `self.root` fallback used in early mode (`aider/coders/base_coder.py:1707`). In `--no-git` sessions from a nested CWD, `GraceEditHook` / `GraceTestHook` then fall back to `os.getcwd()` instead of `self.root`.
4. **M4 — `ContextBudgetLedger` post-shed accounting and non-GRACE shedding (`aider/coders/base_coder.py:2387-2438`)**:
   `apply_combined_context_budget` operates on a copy of `ledger_sections` (`aider/grace.py:1675`), so `base_coder.py:2423-2438` records pre-shed token counts alongside post-shed `shed_blocks`, hardcodes `local_callers=0` and `test_output=0`, and only physically removes shed GRACE messages from `chunks.readonly_files` (non-GRACE blocks listed in `shed_blocks` such as `oracle_context` or `repo_map` are not removed from `chunks`).
5. **M5 — Subprocess stdout streaming cap & custom `--grace-store` rebuild target (`aider/grace.py:549-568, 708-721`)**:
   `SubprocessGraceClient._run_subprocess` checks `len(completed.stdout) > self.config.max_stdout_bytes` after `subprocess.run` completes rather than capping reads incrementally; additionally, `rebuild_cache` runs `load_store.py --repo <repo_root>` (default `<repo_root>/memory/store.jsonl`), which will not refresh a custom `--grace-store` path outside that default location.
6. **M6 — Seatbelt rule-order guard for workspace nesting (`scripts/god_trials/isolation.py:251-257`)**:
   In macOS Seatbelt SBPL, the last matching rule wins. Emitting `(allow file-read* file-write* (subpath "<ws>"))` after `(deny ...)` allows a workspace under `.worktrees`, which is desirable, but adding an assertion that no `denied_subpaths` entry is a child of `ws` would prevent accidental override if misconfigured.
7. **M7 — Wire `validate_evaluator_spec` into `validate_profile` for live-ready profiles (`scripts/god_trials/schema.py:326-327`)**:
   `validate_profile` currently checks only that `profile.evaluator` is non-empty (appropriate for plan-only stub headers). Before authorizing live runs (`status` beyond `PLAN_ONLY`/`DEFERRED_OWNER_APPROVAL`), invoke `validate_evaluator_spec(profile.evaluator)` inside `_run_preflight_checks` so concrete evaluator specs are automatically gated.
